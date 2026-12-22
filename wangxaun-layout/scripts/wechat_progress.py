"""Import only whitelisted WeChat progress fields into the current run log."""
import argparse
from datetime import datetime, timezone
import json
import re
import sys
from pathlib import Path

from xiumi_runlog import append_entries

WRITES = ('create', 'paste', 'metadata', 'cover', 'save')
STAGES = {'create', 'copy', 'target', 'paste', 'metadata', 'audit', 'cover', 'save', 'reopen'}
STEPS = set("""pending copied verify-paste verify-field verify-save paste metadata check-login check-account check-card check-draft
check-source check-fields inspect-empty inspect-error inspect-attempt check-clipboard
check-text check-images wait-images check-order review-crop review-picker review-menu
review-ambiguous review-thumbnail review-empty review-inspect""".split())


def progress(log, paper, slot, events):
    if not re.fullmatch(r'[1-9][0-9]{0,19}', paper) or not 1 <= slot <= 99:
        raise ValueError('请核对秀米编号和当前条目序号')
    if not isinstance(events, list):
        raise ValueError('需要事件数组')
    rows = [json.loads(line) for line in log.read_text(encoding='utf8').splitlines()]
    prior = [r for r in rows if r.get('paper') == paper and r.get('slot') == slot]
    seen = {r.get('id') for r in prior}
    draft = next((r['draft'] for r in reversed(prior) if r.get('draft')), None)
    pending = []
    for e in events:
        if not isinstance(e, dict) or e.get('stage') not in STAGES or e.get('status') not in ('ok', 'error'):
            raise ValueError('阶段或状态无效')
        step = e.get('step', 'interrupted')
        if step not in STEPS and step != 'interrupted':
            raise ValueError('未知操作状态')
        ms = e.get('ms')
        if type(ms) is not int or not 0 <= ms <= 86400000:
            raise ValueError('耗时无效')
        stamp = datetime.fromisoformat(e['at'].replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('时间缺少时区')
        at = stamp.astimezone(timezone.utc).isoformat(timespec='milliseconds')
        key = f"wx:{paper}:{slot}:{at}:{e['stage']}"
        if step == 'pending':
            key += ':pending'
        if key in seen:
            continue
        current = e.get('draft')
        if current is not None:
            if not re.fullmatch(r'[1-9][0-9]{0,19}', str(current)) or (draft and str(current) != draft):
                raise ValueError('草稿编号异常或已变化，先核实目标')
            draft = str(current)
        row = dict(time=at, source='agent', stage='wechat_' + e['stage'], status=e['status'],
                   elapsed_ms=ms, paper=paper, slot=slot, draft=draft, step=step, id=key)
        if row['status'] == 'error':
            row['code'] = step.upper().replace('-', '_')
        pending.append(row)
        seen.add(key)
    append_entries(log, pending)
    history = prior + pending
    return dict(added=len(pending), paper=paper, slot=slot, draft=draft,
                last=history[-1] if history else None,
                create_attempted=any(r['stage']=='wechat_create' for r in history),
                paste_attempted=any(r['stage']=='wechat_paste' for r in history))


def checkpoint(log, paper, slot, stage, draft=None):
    """Persist intent before a browser call that could reset the session."""
    if stage not in WRITES:
        raise ValueError('未知写入步骤')
    previous = progress(log, paper, slot, [])
    if stage == 'create' and (draft or previous['draft'] or previous['paste_attempted']
                              or previous['create_attempted']):
        raise ValueError('已有建稿或写入记录，请先查现有编辑页及草稿箱')
    if stage == 'paste' and previous['paste_attempted']:
        raise ValueError('已有粘贴记录，请先核对正文，禁止直接重贴')
    event = dict(stage=stage, at=datetime.now(timezone.utc).isoformat(), ms=0,
                 step='pending', draft=draft, status='ok')
    return progress(log, paper, slot, [event])


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('log', type=Path)
    cli.add_argument('paper')
    cli.add_argument('slot', type=int)
    cli.add_argument('--draft', help='已核实的微信稿号')
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--before', choices=WRITES)
    mode.add_argument('--import-events', action='store_true', help='read JSON array from stdin')
    args = cli.parse_args()
    try:
        data = json.load(sys.stdin) if args.import_events else []
        if args.draft and not args.before:
            raise ValueError('仅在写入前指定稿号')
        result = (checkpoint(args.log, args.paper, args.slot, args.before, args.draft)
                  if args.before else progress(args.log, args.paper, args.slot, data))
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
        cli.exit(1, f'无法读取转存进度 ({type(exc).__name__})，请核对输入、草稿编号和日志路径。\n')
