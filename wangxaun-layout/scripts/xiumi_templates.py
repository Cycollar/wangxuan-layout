"""Tag-only Xiumi member template selection inside the existing Edge session."""

import json
from pathlib import Path
import re
from time import monotonic

from xiumi_runlog import append_entries, now
from xiumi_reader import wait_reader
from xiumi_layout import template_brief


SHOP = "https://xiumi.us/#/studio/shop/paper"
PAPERS = "https://xiumi.us/#/studio/papers"
DIMENSIONS = ("用途", "行业", "节假", "风格", "色调")
RELAX = ("色调", "风格", "节假", "行业", "用途")
TAG = 'a[ng-click*="onTagSelected(tagLv0)"]'
PREVIEW = '.show-action[ng-click*="onPreviewShowGoodsClicked"]'
DRAFT = re.compile(r"https://xiumi\.us/studio/v5(#/paper/for/[0-9]+/cube/[0-9]+)")
PAPER = re.compile(r"https://xiumi\.us/studio/v5#/paper/for/[0-9]+")
LIMIT = 20
CREATE_WAIT = 6
USE = re.compile(r"另存给自己|(?:会员|立即|直接|点击|免费)?使用(?:此|该|本)?(?:模板)?|套用(?:此|该|本)?模板|用此模板创建图文")
MEMBER = """label[ng-model="goodsesCtrl.priceFilter"][uib-btn-radio="'member'"]"""
SORT = """label[ng-model="goodsesCtrl.sortBy"][uib-btn-radio="'comprehensive'"]"""


class TemplateShop:
    """The agent reads the brief, picks live labels and judges one numbered sheet."""

    def __init__(self, context, log):
        self.page = context.new_page()
        self.log = Path(log)
        self.cache = self.log.parent / "cache"
        self.tags = {}
        self.outline = {}
        self.batch = []
        self.selected = None
        self.preview_access = None
        self.filtered = False
        self.attempted = False
        self.context = context
        self.original_pages = set(context.pages)
        self.creation = self.cache / "creation.json"
        self.existing = set()
        self.pending_link = None

    def open(self):
        if self.attempted:
            raise RuntimeError("已尝试创建，请保留页面并核对结果")
        self.tags, self.batch, self.selected, self.filtered = {}, [], None, False
        self.page.goto(SHOP, wait_until="domcontentloaded")
        self.page.locator(TAG).first.wait_for(state="attached", timeout=15000)
        self._idle()
        self.page.wait_for_function("""() => document.querySelector(
          'label.active[ng-model="goodsesCtrl.priceFilter"]') && document.querySelector(
          'label.active[ng-model="goodsesCtrl.sortBy"]')""", timeout=8000)
        self._guard()
        return self.labels()

    def _guard(self):
        # The router appends tag_id, tag_name, freefilter, page and by_nearest.
        if self.page.url.partition("?")[0] != SHOP:
            raise RuntimeError("WRONG_SHOP 请核对秀米风格排版页面")
        if self.attempted:
            raise RuntimeError("已尝试套用模板，请核对新草稿，勿重复创建")

    def _note(self, status, detail):
        append_entries(self.log, [{"time": now(), "source": "agent", "stage": "template",
                                   "status": status, "detail": detail}])

    def labels(self):
        """Read tag names, including collapsed links already in the page."""
        self._guard()
        return self.page.locator(TAG).evaluate_all(r"""(links, dimensions) => {
          const result = {};
          for (const link of links) {
            const label = link.textContent.trim();
            let group;
            for (let row = link.parentElement; row && row !== document.body; row = row.parentElement) {
              const text = row.textContent.trim();
              const found = dimensions.filter(key => text.startsWith(key) ||
                [...row.children].some(el => el.textContent.trim() === key));
              if (found.length !== 1) continue;
              group = found[0];
              break;
            }
            (result[group || '待核对'] ??= []).push(label);
          }
          return result;
        }""", DIMENSIONS)

    def _click(self, locator):
        self._guard()
        locator.filter(visible=True).click(timeout=3500)
        self._idle()

    def _idle(self):
        # Let the click and route change start the request, then wait for Angular.
        self.page.evaluate("() => new Promise(requestAnimationFrame)")
        self.page.wait_for_function("""() => {
          const root = document.querySelector('label[ng-model="goodsesCtrl.priceFilter"]') || document.body;
          const injector = window.angular?.element(root).injector();
          return !injector || !injector.get('$http').pendingRequests.length;
        }""", timeout=8000)

    def _selected_tags(self):
        return {re.sub(r"\s*[×✕✖]\s*$", "", name).strip()
                for name in self.page.locator(".sel-tag-button:visible").all_inner_texts()}

    def _verify_tags(self):
        # Take a single snapshot with Playwright's visibility rules.
        nodes = self.page.locator(f"{MEMBER}.active:visible, {SORT}.active:visible, .sel-tag-button:visible")
        filters, labels = nodes.evaluate_all("""(nodes, selectors) => [
          selectors.map(s => nodes.filter(e => e.matches(s)).length),
          nodes.filter(e => e.matches('.sel-tag-button')).map(e => e.innerText)
        ]""", [MEMBER, SORT])
        if filters != [1, 1]:
            raise RuntimeError("FILTER_MISMATCH 请核对会员模板与综合排序")
        if {re.sub(r"\s*[×✕✖]\s*$", "", name).strip() for name in labels} != set(self.tags.values()):
            raise RuntimeError("TAG_MISMATCH 请核对已选标签和列表加载状态")

    def select(self, tags):
        """Choose at most one live label per dimension, starting on a clean list."""
        self._guard()
        if not tags or not set(tags) <= set(DIMENSIONS):
            raise ValueError("请按用途、行业、节假、风格、色调提供至少一个标签")
        if self._selected_tags():
            raise RuntimeError("请先清除旧标签再选，放宽当前条件请用 relax()")
        options = self.labels()
        for key, value in tags.items():
            if not isinstance(value, str) or value not in options.get(key, []):
                raise ValueError(f"请核对页面上的{key}标签或展开该行：{value}")
        self.batch, self.selected, self.tags, self.filtered = [], None, {}, False
        for key, value in tags.items():
            link = self.page.locator(TAG).filter(has_text=re.compile(r"^\s*" + re.escape(value) + r"\s*$"))
            if not link.filter(visible=True).count():
                row = self.page.get_by_text(key, exact=True).filter(visible=True)
                expand = row.locator("xpath=ancestor::*[.//*[normalize-space(.)='展开']][1]")
                self._click(expand.get_by_text("展开", exact=True))
            self._click(link)
            self.tags[key] = value
        # A change of tag can reset the price filter. Set these last, and read them back.
        for selector in (MEMBER, SORT):
            if not self.page.locator(selector + ".active:visible").count():
                self._click(self.page.locator(selector))
        self.filtered = True
        return self.sheet()

    def relax(self, dimension=None):
        """Remove one constraint after no usable result. Keep the membership filter."""
        self._guard()
        self._verify_tags()
        key = dimension or next((k for k in RELAX if k in self.tags), None)
        if key not in self.tags:
            raise RuntimeError("NO_MATCH 标签已放宽，仍无适合的会员模板")
        name = self.tags[key]
        self.batch, self.selected = [], None
        self._click(self.page.locator(".sel-tag-button").filter(
            has_text=re.compile(r"^\s*" + re.escape(name) + r"\s*[×✕✖]?\s*$")))
        del self.tags[key]
        return self.sheet()

    def _cards(self):
        return self.page.locator(".show-item:not(.ng-leave):visible").filter(
            has=self.page.locator(".show-tpl-flag:visible"))

    def _rows(self):
        return self._cards().evaluate_all(r"""(cards, limit) => cards.slice(0,limit).map(card => {
          // The first nested img can be the eye icon next to the review count.
          const covers = [...card.querySelectorAll('.show-cover')];
          const bg = covers.map(el => getComputedStyle(el).backgroundImage).find(s => s.startsWith('url('));
          const src = [...card.querySelectorAll('img.show-cover, .show-cover img')]
            .map(img => img.currentSrc || img.src).find(s => s && !/icon-review-count/i.test(s));
          return {title:card.querySelector('.title')?.textContent.trim(), cover:bg || src || ''};
        })""", LIMIT)

    def sheet(self):
        self._guard()
        if not self.filtered:
            raise RuntimeError("请先执行 select() 设置会员模板、综合排序和标签")
        # One wait after all filters. Angular animates outgoing lists alongside the new one.
        self.page.wait_for_function("""() => !document.querySelector(
          '.show-item.ng-leave, .show-item.ng-enter, .sel-tag-button.ng-leave')""", timeout=8000)
        self._verify_tags()
        self.selected = None
        self.batch = []
        # Materialise lazy covers without opening individual previews.
        self._cards().evaluate_all("""async (cards, limit) => {
          for (const card of cards.slice(0,limit)) {
            for (const img of card.querySelectorAll('img')) img.loading = 'eager';
          }
          await new Promise(resolve => requestAnimationFrame(resolve));
        }""", LIMIT)
        rows = self._rows()
        if not rows:
            self._note("skipped", f"当前条件未读到带会员标识的卡片，标签 {self.tags}")
            return None
        if any(not r.get("title") or not r.get("cover") for r in rows):
            raise RuntimeError("COVER_UNAVAILABLE 请核对封面加载状态后重新调用 sheet()")
        output = self.cache / "member-templates.png"
        # Render only the visible card artwork and plain-text labels, never template HTML.
        script = Path(__file__).with_name("xiumi_template_sheet.js").read_text(encoding="utf-8")
        try:
            self.page.evaluate(script, {"rows": rows, "brief": template_brief(self.outline, rows)})
            self.page.locator("#xiumi-member-sheet").screenshot(path=output)
        finally:
            self.page.evaluate("document.getElementById('xiumi-member-sheet')?.remove()")
        self._verify_tags()
        if rows != self._rows():
            raise RuntimeError("LIST_CHANGED 模板列表已变化，请重新生成缩略图")
        self.batch = rows
        self._note("ok", f"综合排序，会员模板 {len(rows)} 套，标签 {self.tags}")
        return output

    def _card(self, number):
        self._guard()
        self._verify_tags()
        if type(number) is not int or not 1 <= number <= len(self.batch):
            raise ValueError("请使用本轮缩略图上的编号")
        if self.batch != self._rows():
            raise RuntimeError("LIST_CHANGED 请核对当前列表与编号")
        return self._cards().nth(number - 1)

    def preview(self, number):
        card = self._card(number)
        self.selected = None
        self.preview_access = None
        card.hover()
        card.locator(PREVIEW).click(timeout=4000)
        modal = self.page.locator(".modal:visible")
        modal.wait_for(timeout=8000)
        iframe = modal.locator('iframe[src]:not([src=""]):not([src="about:blank"])')
        iframe.wait_for(timeout=8000)
        self.preview_frame = iframe.element_handle()
        self.preview_src = self.preview_frame.get_attribute("src")
        self.selected = number
        return self.batch[number - 1]["title"]

    def _access(self):
        """Read only the selected member preview's price, never the designer's prose."""
        modal = self.page.locator(".modal:visible")
        if not self.selected or modal.count() != 1:
            return None
        prices = modal.locator(".price:visible").all_inner_texts()
        if len(prices) != 1:
            return None
        price = prices[0].strip()
        if re.fullmatch(r"会员模板[，,]\s*可免费使用", price):
            return "member"
        if price == "已购买":
            return "owned"

    def member_free(self):
        return self._access() == "member"

    def pick(self, number):
        """One preview, with a picture and exact button labels for visual review."""
        title = self.preview(number)
        modal = self.page.locator(".modal:visible")
        frame = self.preview_frame.content_frame()
        if not frame or not self.preview_src:
            raise RuntimeError("PREVIEW_UNAVAILABLE 请核对所选预览")
        self.preview_frame.scroll_into_view_if_needed(timeout=3500)
        wait_reader(frame)
        output = self.cache / "selected.png"
        self.page.screenshot(path=output, animations="disabled")
        controls = modal.locator('a:visible, button:visible, [role="button"]:visible').all_inner_texts()
        self.preview_access = self._access()
        return {"title": title, "preview": str(output), "memberFree": self.preview_access == "member",
                "access": self.preview_access or "unconfirmed",
                "use": [t.strip() for t in controls if USE.fullmatch(t.strip())],
                "login": any("登录" in t for t in controls)}

    def create(self, button, *, prior_page=None):
        """Click one verified member-use control in the chosen preview or card."""
        from playwright.sync_api import TimeoutError as BrowserTimeout
        if self.creation.exists():
            raise RuntimeError("CREATE_ATTEMPTED 本次已有建稿记录，请只读查找，勿重复创建")
        if not self.selected:
            raise RuntimeError("请先打开选定会员模板的预览并确认可用")
        if not USE.fullmatch(button):
            raise ValueError("请核对会员使用入口，禁止购买、支付、兑换或开通会员")
        if not self.preview_access or self.preview_access == "owned" and button != "另存给自己":
            raise RuntimeError("MEMBER_UNCONFIRMED 请核对会员模板预览、权益和使用入口")
        # Snapshot just the visible edit IDs, never open any existing work.
        self.existing = self._prior_links(prior_page)
        if prior_page is not None:
            self.page.bring_to_front()
        card = self._card(self.selected)
        modal = self.page.locator(".modal:visible")
        scope = modal if modal.count() else card
        if scope is card:
            card.hover()
        elif (not self.preview_frame.evaluate("el => el.isConnected && el.getBoundingClientRect().width > 0")
              or self.preview_frame.get_attribute("src") != self.preview_src):
            raise RuntimeError("预览已切换，请重新核对会员模板")
        if (scope is card and button == "另存给自己" or
                scope is modal and self._access() != self.preview_access):
            raise RuntimeError("MEMBER_UNCONFIRMED 模板权益与预览不一致，未点击")
        # Inspect actionable controls, never the designer's free-form introduction.
        actions = scope.locator('a:visible, button:visible, .btn:visible, [role="button"]:visible')
        if any(re.search(r"支付|购买|兑换|米点|扣费|开通会员|续费|登录|[￥¥]", t)
               for t in actions.all_inner_texts()):
            raise RuntimeError("MEMBER_UNCONFIRMED 请核对登录状态及会员权益，未点击")
        control = actions.filter(has_text=re.compile(r"^\s*" + re.escape(button) + r"\s*$"))
        if control.count() != 1 or not control.is_enabled():
            raise RuntimeError("使用入口不唯一或不可用，请检查当前预览和会员权益")
        self.original_pages = set(self.context.pages)
        self.existing.update(link for p in self.original_pages if (link := self._edit_link(p.url)))
        self.started_ms = self.page.evaluate("Date.now()")
        # An interrupted click must not turn into a second copy after a console restart.
        with self.creation.open("x", encoding="utf-8") as out:
            json.dump({"start": self.started_ms, "existing": sorted(self.existing),
                       "title": self.batch[self.selected - 1]["title"]}, out, ensure_ascii=False)
        self.attempted = True
        self._note("start", f"已选第 {self.selected} 套，准备创建一份会员模板草稿")
        try:
            control.click(timeout=5000)
            self._await_creation()
        except BrowserTimeout:
            self._note("error", "建稿或回执等待超时，只读核对新稿")
        if not self.created_pages():
            self.pending_link = self.find_created()
            raise RuntimeError("DRAFT_REVIEW_REQUIRED 请核对账号、所选模板和候选 " +
                               self.pending_link + "，不要再次创建")
        return self.created()

    def _await_creation(self):
        from playwright.sync_api import TimeoutError as BrowserTimeout
        until = monotonic() + CREATE_WAIT
        while monotonic() < until:
            if self.created_pages() or self.page.is_closed():
                break
            receipt = self.page.locator(".modal:visible").filter(has_text="另存成功")
            if receipt.count():
                self._follow_receipt(receipt)
                break
            # A popup can arrive immediately after the click. Wake on it, while
            # still polling boundedly for the site's alternative in-page receipt.
            try:
                # An about:blank popup can acquire its draft URL just after the
                # page event. Sample a few early frames before longer waits.
                delay = 32 if until - monotonic() > CREATE_WAIT - .32 else 100
                self.context.wait_for_event("page", timeout=delay)
            except BrowserTimeout:
                pass

    @staticmethod
    def _edit_link(href):
        if not isinstance(href, str):
            return None
        if PAPER.fullmatch(href):
            href += "/cube/0"
        return href if DRAFT.fullmatch(href) and href.endswith("/cube/0") else None

    def _papers(self, page):
        page.goto(PAPERS, wait_until="domcontentloaded", timeout=6000)
        cards = page.locator(".show-item:visible:not(.ng-leave)")
        cards.first.wait_for(timeout=2200)
        page.wait_for_function("() => !document.querySelector('.show-item.ng-enter,.show-item.ng-leave')",
                               timeout=2500)
        if page.url.partition("?")[0] != PAPERS:
            raise RuntimeError("DRAFT_UNCONFIRMED 请核对我的图文页面和登录账号")
        return cards

    def _prior_links(self, prior_page=None):
        from playwright.sync_api import Error as BrowserError
        page = prior_page or self.context.new_page()
        try:
            links = self._papers(page).evaluate_all("""cards => cards.flatMap(card =>
              [...card.querySelectorAll('a[href]')].map(a => a.href))""")
            return {link for href in links if (link := self._edit_link(href))}
        except (BrowserError, RuntimeError):
            self._note("skipped", "建稿前作品列表不可用，仍须唯一回执或独立人工核对")
            return set()
        finally:
            if prior_page is None:
                page.close()

    def find_created(self):
        """Read a possible candidate only. No editor open, upload, confirmation or retry."""
        from playwright.sync_api import Error as BrowserError
        if not self.creation.is_file():
            raise RuntimeError("NO_CREATE_RECORD 本次没有建稿记录")
        record = json.loads(self.creation.read_text(encoding="utf-8"))
        self.started_ms, self.existing = record["start"], set(record["existing"])
        page = self.context.new_page()
        try:
            link = self._receipt_link(self._papers(page), record["title"])
            self._note("ok", "只读查到唯一同名新候选，仍需核对账号和画布")
            return link
        except BrowserError as exc:
            raise RuntimeError("DRAFT_UNCONFIRMED 未能读取作品列表，请检查建稿结果，勿重建") from exc
        finally:
            page.close()

    def _follow_receipt(self, receipt):
        """Some member templates only acknowledge the copy, without opening an editor."""
        title = self.batch[self.selected - 1]["title"]
        message = (r"""另存成功\s*['"‘“]""" + re.escape(title) +
                   r"""['"’”]\s*已(?:经)?成功保存到\s*['"‘“]我的图文['"’”]\s*中[。！!]?\s*确定""")
        if (receipt.count() != 1 or not re.fullmatch(message, receipt.inner_text().strip()) or
                self.page.url.partition("?")[0] != SHOP):
            raise RuntimeError("DRAFT_UNCONFIRMED 另存回执与所选模板不符，请核对，勿重建")
        receipt.get_by_text("确定", exact=True).click(timeout=3500)
        receipt.wait_for(state="hidden", timeout=3500)
        if self.created_pages():
            return
        self.page.get_by_text("我的图文", exact=True).filter(visible=True).click(timeout=4000)
        self.page.wait_for_url(re.compile(re.escape(PAPERS) + r"(?:\?.*)?$"), timeout=6000)
        self._idle()
        cards = self.page.locator(".show-item:visible:not(.ng-leave)")
        cards.filter(has=self.page.locator(".title").filter(
            has_text=re.compile(r"^\s*" + re.escape(title) + r"\s*$"))).first.wait_for(timeout=6000)
        self.page.wait_for_function("() => !document.querySelector('.show-item.ng-enter,.show-item.ng-leave')",
                                    timeout=6000)
        try:
            href = self._receipt_link(cards, title)
        except RuntimeError:
            # A valid acknowledgement can precede the final date or edit link.
            # Let create() do the same independent, read-only lookup as a timeout.
            self._note("error", "另存回执已匹配，当前作品列表未确认唯一新稿，只读复查一次")
            return
        if not self.created_pages():
            self.context.new_page().goto(href, wait_until="commit", timeout=15000)
        if [p.url for p in self.created_pages()] != [href]:
            raise RuntimeError("DRAFT_UNCONFIRMED 新开页与作品回执不一致，勿重建")
        self._note("ok", "已匹配另存回执、作品标题、创建分钟和唯一编辑入口")

    def _receipt_link(self, cards, title):
        # The site renders local time only to the minute. Count cards, not repeated title nodes.
        candidates = cards.evaluate_all(r"""(cards, [title, start]) => {
          const now = Date.now();
          return cards.filter(card => [...card.querySelectorAll('.title')].some(e =>
            e.textContent.trim() === title)).map(card => {
              const dates = card.querySelectorAll('.time');
              const m = dates.length === 1 && dates[0].textContent.trim()
                .match(/^(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2}):(\d{2})(?::[0-5]\d)?$/);
              const date = m && new Date(+m[1], +m[2]-1, +m[3], +m[4], +m[5]);
              const time = date && date.getMonth() === +m[2]-1 && date.getDate() === +m[3] &&
                date.getHours() === +m[4] && date.getMinutes() === +m[5] && date.getTime();
              const links = [...card.querySelectorAll('a[href]')].filter(a => a.textContent.trim()==='编辑');
              return {fresh: !!time && time >= Math.floor(start/60000)*60000 &&
                       time <= Math.min(now, start + 120000),
                      href:links.length===1 ? links[0].href : null};
          });
        }""", [title, self.started_ms])
        # Only proven pre-existing IDs may be excluded. An unknown or duplicated card still blocks.
        remaining = [(self._edit_link(c["href"]), c["fresh"]) for c in candidates]
        remaining = [(href, fresh) for href, fresh in remaining if href not in self.existing]
        if len(remaining) != 1 or not remaining[0][1]:
            raise RuntimeError("DRAFT_UNCONFIRMED 同名作品不唯一或时间不符，请核对回执，勿重建")
        href = remaining[0][0]
        if not href:
            raise RuntimeError("DRAFT_UNCONFIRMED 未定位本次唯一的新稿编辑入口，勿重建")
        return href

    def created_pages(self):
        return [p for p in self.context.pages if (p is self.page or p not in self.original_pages)
                and DRAFT.fullmatch(p.url)]

    def created(self):
        matches = self.created_pages()
        if len(matches) != 1 or matches[0].url in self.existing:
            raise RuntimeError("DRAFT_UNCONFIRMED 请核对页面、提示和作品列表，勿再次点击创建")
        self._note("ok", "已识别唯一新稿编辑页，进入双页核验")
        return matches[0]
