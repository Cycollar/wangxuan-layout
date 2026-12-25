"""Xiumi MCP read path. The model-facing connector handles any explicitly authorized write."""

import json
from pathlib import Path
import re
import shutil
import subprocess
from threading import Timer
from time import monotonic
from urllib.parse import urlsplit


READ = frozenset({"get_user_info", "get_show_detail", "get_show_edit_spec", "get_show_skeleton",
                  "get_show_fragment_spec"})


def paper_id(value):
    if not re.fullmatch(r"[1-9][0-9]{0,15}", str(value)) or int(value) >= 2**53:
        raise ValueError("MCP_SHOW_ID 请输入本稿的数字编号")
    return int(value)


def unpack(reply, *, text=False):
    if reply.get("isError"):
        if any("已有样刊片段" in item.get("text","") for item in reply.get("content",[])):
            raise RuntimeError("MCP_FRAGMENT 该稿已有样刊片段")
        raise RuntimeError("MCP_REJECTED 接口未能读取该稿，核对授权、稿号和作品类型")
    if not text and isinstance(reply.get("structuredContent"), dict):
        return reply["structuredContent"]
    raw = "\n".join(c["text"] for c in reply.get("content",[]) if c.get("type")=="text")
    if text and raw:
        return raw
    try:
        value = json.JSONDecoder().raw_decode(raw.lstrip())[0]
        if not isinstance(value, dict):
            raise ValueError
        return value
    except ValueError:
        raise RuntimeError("MCP_FORMAT 未收到可识别的秀米响应") from None


class Reader:
    """Reuse one local Codex stdio session. Never read secrets, run a model turn, or bind a write tool."""

    def __init__(self, workspace, account):
        self.root = Path(workspace).resolve(strict=True)
        if not (self.root/".codex"/"config.toml").is_file() or not isinstance(account,str) or not account.strip():
            raise ValueError("MCP_WORKSPACE 请指定配置了秀米的工作区和预期账号昵称")
        self.account = account
        self.sequence = 0
        self.proc = None

    def __enter__(self):
        if self.proc is not None:
            raise RuntimeError("MCP_ACTIVE 请复用当前读取会话")
        exe = shutil.which("codex")
        if not exe:
            raise RuntimeError("MCP_CLIENT 未找到 Codex 客户端，使用当前连接的秀米工具或 Edge")
        self.proc = subprocess.Popen([exe,"app-server","--listen","stdio://"],cwd=self.root,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     encoding="utf-8", creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            self._rpc("initialize", {"clientInfo":{"name":"xiumi_layout_review","version":"1.0.0"},
                                    "capabilities":{"experimentalApi":True}})
            self._rpc("initialized", {})
            self.thread = self._rpc("thread/start", {"cwd":str(self.root),"ephemeral":True,
                                    "sandbox":"read-only","environments":[]})["thread"]["id"]
            self.verify_account()
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self,*_):
        self.close()

    def close(self):
        if self.proc is not None:
            proc, self.proc = self.proc, None
            try:
                proc.stdin.close()
                proc.wait(timeout=2)
            except (OSError,subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
            finally:
                proc.stdout.close()

    def _rpc(self, method, params):
        self.sequence += 1
        req = {"method":method,"params":params}
        if method != "initialized":
            req["id"] = self.sequence
        timer = Timer(25,self.proc.kill)
        timer.daemon = True
        timer.start()
        try:
            print(json.dumps(req),file=self.proc.stdin,flush=True)
            if "id" not in req:
                return
            for line in self.proc.stdout:
                result = json.loads(line)
                if "method" in result:
                    if "id" in result:
                        raise RuntimeError("MCP_INTERACTIVE 请用本次已授权的秀米连接核对")
                    continue
                if result.get("id") == self.sequence:
                    if "error" in result:
                        raise RuntimeError("MCP_READ_FAILED 请检查当前工作区的秀米授权和客户端")
                    return result["result"]
            raise RuntimeError("MCP_UNAVAILABLE 秀米查询超时或本地连接关闭")
        finally:
            timer.cancel()

    def _read(self, name, **args):
        if name not in READ:
            raise ValueError("MCP_READ_ONLY 这里只允许读取账号、目标稿和排版规格")
        if self.proc is None:
            raise RuntimeError("MCP_INACTIVE 请先打开秀米读取会话")
        result = self._rpc("mcpServer/tool/call",{"threadId":self.thread,"server":"xiumi","tool":name,
                           "arguments":dict(args,user_intent="新宣排版技能只读核对账号、图文结构与保存结果")})
        return unpack(result,text=name not in {"get_user_info","get_show_detail"})

    def verify_account(self):
        if self._read("get_user_info").get("nickname") != self.account:
            raise RuntimeError("MCP_ACCOUNT 秀米授权账号与目标账号不一致")

    def read(self, show_id):
        sid = paper_id(show_id)
        start = monotonic()
        detail = self._read("get_show_detail",show_id=sid)
        spec = self._read("get_show_edit_spec",show_id=sid)
        result = snapshot(sid,detail,spec,self.account)
        result["read_ms"] = round((monotonic()-start)*1000)
        return result

    def structure(self, show_id):
        sid = paper_id(show_id)
        try:
            return "skeleton", self._read("get_show_skeleton",show_id=sid,detail="full")
        except RuntimeError as e:
            if not str(e).startswith("MCP_FRAGMENT"):
                raise
            return "fragment", self._read("get_show_fragment_spec",show_id=sid)


def parse_spec(raw):
    """Parse edit views only. Do not conflate the sample and edit version domains."""
    lines = raw.splitlines()
    version = lines and re.fullmatch(r"JIANPU 2 spec_version=(\S+)",lines[0])
    if not version:
        raise ValueError("MCP_SPEC_VERSION 请重取编辑规格")
    slots, meta, attributes, layers = {}, {}, [], []
    budget = None
    for line in lines[1:]:
        line = line.lstrip()
        if line.startswith("# 摘要"):
            budget = re.search(r"文本槽\s*(\d+)、图片槽\s*(\d+)",line)
        if not line or line.startswith("#"):
            continue
        header, _, value = line.partition(" ex:")
        fields = header.split(" note:",1)[0].split()
        if (fields[0]=="META" and len(fields)>=2 and fields[1].startswith("work_")
                and fields[1] not in meta and fields[1] not in slots and not layers):
            meta[fields[1]]=value
        elif fields[0]=="LAYER" and len(fields)>=2 and fields[1] not in layers:
            layers.append(fields[1])
        elif fields[0]=="@" and layers:
            attributes.append(line)
        elif (fields[0]=="S" and len(fields)>=3 and fields[2] in ("TXT","IMG") and layers
              and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,79}",fields[1]) and fields[1] not in meta
              and fields[1] not in slots and not fields[1].startswith("work_")):
            slots[fields[1]]={"kind":fields[2],"value":value,"layer":layers[-1],"flags":fields[3:]}
        else:
            raise ValueError("MCP_SPEC_FORMAT 未识别的规格、重复槽或样刊视图，请改用画布核对")
    counts = [sum(s["kind"]==kind for s in slots.values()) for kind in ("TXT","IMG")]
    if not budget or not layers or counts!=list(map(int,budget.groups())) or "work_title" not in meta:
        raise ValueError("MCP_SPEC_INCOMPLETE 规格缺失或槽位数不一致，请重新读取")
    return {"version":version[1],"meta":meta,"layers":layers,"slots":slots,
            "attributes":attributes,"counts":counts}


def snapshot(show_id,detail,spec,account):
    sid=paper_id(show_id)
    base=f"https://xiumi.us/studio/v5#/paper/for/{sid}"
    view=parse_spec(spec)
    if (paper_id(detail.get("show_id"))!=sid or detail.get("type_text")!="paper" or
            detail.get("edit_url") not in (base,base+"/cube/0") or not detail.get("saved_at") or
            view["meta"]["work_title"]!=detail.get("title") or not account):
        raise ValueError("MCP_TARGET 请核对图文类型、账号、稿号、标题和编辑权限")
    return {"id":sid,"account":account,"saved":detail["saved_at"],"release":detail.get("release_at"),
            "view":view}


def preview_link(detail, show_id):
    if paper_id(detail.get("show_id"))!=paper_id(show_id):
        raise ValueError("MCP_TARGET 稿件编号不一致")
    url=detail.get("preview_url") or (detail.get("show_url") if detail.get("release_at") else None)
    parts=urlsplit(url or "")
    if (parts.scheme!="https" or parts.netloc!="v.xiumius.cn" or
            not re.fullmatch(r"/board/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+/?",parts.path)
            or "\\" in url or any(c.isspace() for c in url)):
        raise ValueError("MCP_PREVIEW 缺少可核实的读者链接，请改用已重开核验的预览")
    return url


class Board:
    """Isolated reader tab. It has no editor controls and cannot trigger the editor's autosave."""

    def __init__(self, page, url):
        from xiumi_reader import wait_reader
        self.page=page
        self.cdp=page.context.new_cdp_session(page)
        page.set_content('<style>body{margin:0}iframe{border:0}</style><iframe width="375" height="745"></iframe>')
        host=page.locator("iframe").element_handle()
        host.evaluate("(e,u)=>e.src=u",url)
        self.frame=host.content_frame()
        self.frame.wait_for_url(re.compile(r"^https://v\.xiumius\.cn/board/"),timeout=15000)
        self.url=self.frame.url
        wait_reader(self.frame)
        self._guard()

    def _guard(self):
        if (self.page.is_closed() or self.page.url!="about:blank" or self.frame.is_detached() or
                self.frame.url!=self.url or not self.url.startswith("https://v.xiumius.cn/board/")):
            raise RuntimeError("MCP_PREVIEW_CHANGED 预览页面已变化")


def inspect_saved(reader, context, show_id, directory, *, headings=(), captions=(),
                  widths=(320,360,375,414), full=True):
    """Check a saved reader directly. Use only MCP-returned URLs, never log transient links."""
    from playwright.sync_api import Error as BrowserError
    from xiumi_reader import capture_albums, capture_reader, phone_widths
    reader.verify_account()
    state=reader.read(show_id)
    slots=state["view"]["slots"]
    if set(headings)&set(captions) or any(slots.get(n,{}).get("kind")!="TXT" for n in (*headings,*captions)):
        raise ValueError("MCP_LABELS 请使用当前编辑视图中已确认的文字槽名")
    detail=reader._read("get_show_detail",show_id=state["id"])
    if detail.get("saved_at")!=state["saved"]:
        raise RuntimeError("MCP_STALE 稿件已更新，请重新读取")
    url=preview_link(detail,state["id"])
    page=context.new_page()
    try:
        board=Board(page,url)
        # An expired or redirected URL must not be accepted simply because it renders a reader.
        title=state["view"]["meta"]["work_title"]
        if not board.frame.evaluate("""title=>{
          const clean=s=>s.replace(/[\\s\\u200b]+/g,'');
          const head=document.querySelector('.tn-board-head');
          return !!title && !!head && clean(head.textContent).includes(clean(title));
        }""",title):
            raise RuntimeError("MCP_PREVIEW_IDENTITY 读者页标题无法核实，请按编辑器流程检查")
        path=Path(directory)/f"reader-{state['id']}"
        path.mkdir(exist_ok=True)
        shots=capture_reader(board,path) if full else []
        albums=capture_albums(board,path) if full else []
        rows=phone_widths(board,[slots[n]["value"] for n in headings],widths,
                          [slots[n]["value"] for n in captions],evidence=path)
        board._guard()
        stable(state,reader.read(show_id))
        (path/"widths.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf8")
        (path/"albums.json").write_text(json.dumps(albums,ensure_ascii=False,indent=2),encoding="utf8")
        return {"widths":rows,"shots":shots,"albums":albums,"path":path}
    except BrowserError:
        raise RuntimeError("MCP_PREVIEW 未读到稳定的手机预览，请核实登录或链接有效期") from None
    finally:
        page.close()


def verify_edge(context, account):
    """Check the existing session via a separate read-only works-list tab."""
    from playwright.sync_api import Error as BrowserError
    tab=context.new_page()
    try:
        tab.goto("https://xiumi.us/#/studio/papers",wait_until="domcontentloaded",timeout=15000)
        node=tab.locator('.user-info-toggle .nickname[ng-bind="status.auth.userInfo.nickname"]:visible')
        node.wait_for(timeout=8000)
        if (tab.url.partition("?")[0]!="https://xiumi.us/#/studio/papers" or
                node.inner_text().strip()!=account):
            raise RuntimeError("EDGE_ACCOUNT 请检查秀米登录和作品空间")
    except BrowserError as exc:
        raise RuntimeError("EDGE_ACCOUNT 无法核对 Edge 账号，未进行双端操作") from exc
    finally:
        tab.close()


def native(editor):
    script=Path(__file__).with_name("xiumi_native.js").read_text(encoding="utf-8")
    return editor.run("return (\n"+script+"\n)")


def key(slot):
    value=slot["value"]
    if slot["kind"]=="IMG":
        if value.startswith("//img.xiumi.us/xmi/"):
            value="https:"+value
    else:
        value=re.sub(r"[\s\u200b]+","",value)
    return slot["kind"],value


def align(server, canvas):
    """Match only unique in-order occurrences. Counts do not establish visual equivalence."""
    view=server["view"]
    if (canvas["draft"]!=f"#/paper/for/{server['id']}/cube/0" or canvas["title"]!=view["meta"]["work_title"]
            or canvas["desc"]!=view["meta"].get("work_desc","")):
        raise ValueError("MCP_CANVAS_TARGET 稿号、标题或摘要与当前画布不一致")
    rows=canvas["slots"]
    available=[key(s) for s in rows]
    def locate(reverse):
        remaining=range(len(rows)-1,-1,-1) if reverse else range(len(rows))
        result={}
        for name in reversed(view["slots"]) if reverse else view["slots"]:
            wanted=key(view["slots"][name])
            if not wanted[1]:
                continue
            index=next((i for i in remaining if available[i]==wanted),None)
            if index is not None:
                result[name]=index
                remaining=range(index-1,-1,-1) if reverse else range(index+1,len(rows))
        return result
    left,right=locate(False),locate(True)
    mapping={n:i for n,i in left.items() if right.get(n)==i}
    used=set(mapping.values())
    relaxed=[name for name,i in mapping.items() if rows[i]["kind"]=="TXT" and
             rows[i]["value"]!=view["slots"][name]["value"]]
    return {"groups":canvas["groups"],"text":sum(s["kind"]=="TXT" for s in rows),
            "images":sum(s["kind"]=="IMG" for s in rows),
            "bold":sum(bool(s.get("bold")) for s in rows),
            "footer":sum(s["footer"] for s in rows),"mapped":mapping,"whitespace":relaxed,
            "unmapped":[n for n in view["slots"] if n not in mapping],
            "extra":[i for i in range(len(rows)) if i not in used],
            "simple":[n for n,i in mapping.items() if rows[i].get("plain") and
                      not rows[i].get("linked") and not rows[i].get("bold") and
                      not rows[i]["footer"] and n not in relaxed and
                      "role:body" in view["slots"][n]["flags"] and
                      set(view["slots"][n]["flags"]) <= {"role:body","opt","req"}]}


def stable(before, latest):
    """spec_version protects structure only. Check the current content and saved time too."""
    if any(before[k]!=latest[k] for k in ("id","account","release","view","saved")):
        raise RuntimeError("MCP_STALE 稿件、账号、保存时间、内容或结构已变化，请重读，不要覆盖")


def preflight(server,canvas,replacements):
    """Build a dry run for a known native slot. Never infer approval or dispatch a write."""
    info=align(server,canvas)
    view=server["view"]
    if server["release"]:
        raise ValueError("MCP_RELEASED 已发布作品只读核对，请先确认编辑范围和草稿")
    if len(view["layers"])!=1 or info["unmapped"] or not isinstance(replacements,dict) or not replacements:
        raise ValueError("MCP_SCOPE 仅处理可完整定位的单层编辑视图")
    bindings,material=[],[]
    for name,value in replacements.items():
        if not isinstance(value,str) or not value.strip() or re.search(r"[\x00-\x1f\u2028\u2029]",value):
            raise ValueError("MCP_TEXT 请保留有效单段文字，复杂改动使用画布")
        if name in ("work_title","work_desc"):
            limit=60 if name=="work_title" else 120
            if name not in view["meta"] or len(value)>limit:
                raise ValueError("MCP_LIMIT 缺少元信息槽或超长，避免自动截断")
            old=view["meta"][name]
        elif name in info["simple"]:
            old=view["slots"][name]["value"]
            start=0
            while start<min(len(old),len(value)) and old[start]==value[start]:
                start+=1
            end=0
            while end<min(len(old),len(value))-start and old[-1-end]==value[-1-end]:
                end+=1
            if (max(len(old),len(value))-start-end > min(30,len(old)//2) or
                    re.search(r"(?i)https?://|[\[\]<>]|左右滑动|扫码关注|微信公众号",old+value)):
                raise ValueError("MCP_RICH 请在画布核对大段改写、链接或交互提示")
        else:
            raise ValueError("MCP_PROTECTED 只准改核实的纯正文小段或标题摘要，其他位置用原生控件")
        if old==value:
            raise ValueError("MCP_NO_CHANGE 无变化，不重复提交")
        i=len(material)
        bindings.append({"slot":name,"material":{"index":i}})
        material.append({"index":i,"type":"text","text":value})
    return {"show_id":server["id"],"spec_version":view["version"],"dry_run":True,
            "bindings":bindings,"material":{"content_items":material},
            "user_intent":"对已确认稿件的指定文字槽做无写入排版预检"}


def check_dry_run(request,raw):
    """A successful validation can still mean a full replacement and style loss."""
    if request.get("dry_run") is not True:
        raise ValueError("MCP_DRY_RUN 预检必须明确不写入")
    try:
        payload=json.JSONDecoder().raw_decode(raw.lstrip())[0]
    except (ValueError, AttributeError):
        raise RuntimeError("MCP_PREFLIGHT 预检结果无法核实") from None
    if (not isinstance(payload,dict) or payload.get("valid") is not True or payload.get("errors")
            or payload.get("warnings") or re.search("整槽替换|丢失|未检测到变化|截断",raw)):
        raise RuntimeError("MCP_PREFLIGHT 预检未通过或存在内容与样式风险")
    names=[b["slot"] for b in request["bindings"]]
    verdict=re.findall(r"(?m)^预检通过且零副作用（槽位更新（(\d+) 个）：([^）\n]+)）",raw)
    if (len(verdict)!=1 or int(verdict[0][0])!=len(names) or
            sorted(verdict[0][1].split("、"))!=sorted(names)):
        raise RuntimeError("MCP_PREFLIGHT 预检槽位清单与本次请求不符")
    patches=re.findall(r"(?m)^# 判定：([A-Za-z0-9_]+) 修补——节点内改字\s*$",raw)
    if sorted(patches)!=sorted(n for n in names if not n.startswith("work_")):
        raise RuntimeError("MCP_PATCH_REQUIRED 未确认节点内修补，不进行整槽替换")
    return True


def verify_change(server,canvas,latest,current,replacements):
    """Account for every slot, including those the MCP projection does not expose."""
    from copy import deepcopy
    expected=deepcopy(server["view"])
    native_rows=deepcopy(canvas["slots"])
    mapping=align(server,canvas)["mapped"]
    for name,value in replacements.items():
        if name in ("work_title","work_desc"):
            expected["meta"][name]=value
        else:
            expected["slots"][name]["value"]=value
            slot=native_rows[mapping[name]]
            if not slot.get("plain") or slot.get("footer"):
                raise ValueError("MCP_PROTECTED 仅核对已定位的纯正文修改")
            slot.update(value=value,lines=[value])
    check=align(latest,current)
    result={"target":all(server[k]==latest[k] for k in ("id","account","release")),
            "slots":expected==latest["view"] and not check["unmapped"],
            "native":native_rows==current["slots"],
            "structure":canvas["groups"]==current["groups"] and canvas["structure"]==current["structure"],
            "templates":canvas["templates"]==current["templates"]}
    return {"verified":all(result.values()),"checks":result,"changed":list(replacements)}


def review(editor, reader, *, expected=None):
    """Read the configured MCP and a fresh Edge editor without touching the canvas."""
    match=re.fullmatch(r"https://xiumi\.us/studio/v5#/paper/for/(\d+)/cube/0",editor.url)
    if not match:
        raise ValueError("MCP_TARGET 请使用已确认的图文主稿")
    reader.verify_account()
    verify_edge(editor.page.context,reader.account)
    server=reader.read(match[1])
    if expected is not None:
        stable(expected,server)
    canvas=native(editor)
    info=align(server,canvas)
    return server,canvas,info


def summary(server, canvas, info):
    """No raw manuscript, contact, preview link or image URL in the run log."""
    return {"draft":server["id"], "read_ms":server["read_ms"], "groups":canvas["groups"],
            "slots":len(server["view"]["slots"]), "matched":len(info["mapped"]),
            "unmapped":info["unmapped"],"whitespace":info["whitespace"],
            "native_extra":len(info["extra"]),"bold":info["bold"],"footer":info["footer"],
            "simple":info["simple"]}


def check_submission(reader, editor, check, server, canvas, replacements, raw):
    """After a dry run capture fresh independent evidence before handing off a one-use payload."""
    request=preflight(server,canvas,replacements)
    check_dry_run(request,raw)
    check._guard()
    check.navigate()
    _,fresh,_=review(check,reader,expected=server)
    if (fresh!=canvas or native(editor)!=canvas):
        raise RuntimeError("MCP_STALE 画布或重开页有变化，请保留现有内容并核实")
    stable(server,reader.read(server["id"]))
    request.update(dry_run=False,user_intent="仅提交本次已核实的修改槽，保留其他图文和属性")
    return request
