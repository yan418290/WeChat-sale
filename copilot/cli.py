"""命令行入口。

常用：
    python -m copilot.cli init
    python -m copilot.cli demo
    python -m copilot.cli serve
    python -m copilot.cli tick
    python -m copilot.cli pending
"""

from __future__ import annotations

import argparse
import json
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .acceptance import AcceptanceError, evaluate, load_gold, summarize
from .channels import MockChannel, build_channels
from .config import Config
from .heartbeat import Heartbeat
from .importer import Importer, ImporterError
from .knowledge import KnowledgeBase, KnowledgeError
from .models import HandlingResult, IncomingMessage
from .narad_adapter import NaradAdapter
from .notify import Notifier
from .orchestration import Orchestrator
from .store import Store
from .workbench import Workbench

__all__ = ["main", "build_parser"]


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=None, help="配置文件路径")

    parser = argparse.ArgumentParser(prog="copilot", description="成交副驾（外挂式销售成交助手）")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[common], help="生成配置并初始化数据库")
    p.add_argument("--force", action="store_true", help="覆盖已有 config.json")

    p = sub.add_parser("demo", parents=[common], help="离线端到端演示（Mock 渠道 + Fake 模型）")
    p.add_argument("--name", default="张工")
    p.add_argument("--key", default="demo-001")
    p.add_argument("--text", action="append", help="自定义客户消息，可重复")
    p.add_argument("--reset", action="store_true", help="清空 data/demo 后重跑")

    p = sub.add_parser("serve", parents=[common], help="启动文件桥接巡检与人工工作台")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--tick-seconds", type=int, default=30, help="巡检间隔，0 表示不自动巡检")

    p = sub.add_parser("ingest", parents=[common], help="注入一条客户消息并立即处理")
    p.add_argument("--channel", choices=["wecom", "wechat"], default="wecom")
    p.add_argument("--key", default="", help="渠道客户唯一键（wxid/备注等）")
    p.add_argument("--name", default="", help="客户昵称")
    p.add_argument("--text", required=True)
    p.add_argument("--type", default="text", choices=["text", "voice", "image", "file", "link"])

    p = sub.add_parser("tick", parents=[common], help="处理已入库消息并执行心跳（不采集渠道）")
    p.add_argument("--no-heartbeat", action="store_true")

    p = sub.add_parser("pending", parents=[common], help="查看待人工确认队列")

    p = sub.add_parser("approve", parents=[common], help="记录待确认项已由人工复制发送")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--text", default="", help="替换后的回复内容")

    p = sub.add_parser("reject", parents=[common], help="驳回待确认项")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--note", default="")

    p = sub.add_parser("takeover", parents=[common], help="开启/解除人工接管")
    p.add_argument("--customer", type=int, required=True)
    p.add_argument("--off", action="store_true")

    p = sub.add_parser("won", parents=[common], help="标记成交")
    p.add_argument("--customer", type=int, required=True)
    p.add_argument("--amount", type=float, default=0, help="成交金额（元）")
    p.add_argument("--date", default="", help="成交日期 YYYY-MM-DD")
    p.add_argument("--note", default="", help="备注")

    p = sub.add_parser("lost", parents=[common], help="标记战败")
    p.add_argument("--customer", type=int, required=True)
    p.add_argument("--reason", default="", help="战败原因")
    p.add_argument("--note", default="", help="备注")

    p = sub.add_parser("attribution", parents=[common], help="查看成交与话术归因")

    p = sub.add_parser("heartbeat", parents=[common], help="只执行心跳规则")

    p = sub.add_parser("stats", parents=[common], help="查看统计与会话")

    p = sub.add_parser("opening", parents=[common], help="生成开场白")
    p.add_argument("--customer", type=int, required=True)

    p = sub.add_parser("call-script", parents=[common], help="生成电话逐字稿（M9）")
    p.add_argument("--customer", required=True, help="客户 ID 或姓名")
    p.add_argument("--reason", default="", help="转电话原因")

    p = sub.add_parser("log-call", parents=[common], help="通话后回写纪要（M9）")
    p.add_argument("--customer", required=True, help="客户 ID 或姓名")
    p.add_argument("--summary", required=True, help="通话纪要")
    p.add_argument("--outcome", default="", help="结果，如 已接通/未接/拒接/已约下一步")
    p.add_argument("--duration", type=int, default=0, help="通话时长（分钟）")
    p.add_argument("--at", default="", help="通话时间 ISO，默认现在")

    p = sub.add_parser("import-transcript", parents=[common], help="导入历史聊天文本")
    p.add_argument("--name", required=True)
    p.add_argument("--file", default="", help="文本文件路径")
    p.add_argument("--text", default="", help="直接粘贴的聊天记录")
    p.add_argument("--channel", choices=["wecom", "wechat"], default="")
    p.add_argument("--key", default="", help="渠道客户唯一键，提供后自动确认身份")
    p.add_argument("--source", default="历史导入")
    p.add_argument("--no-session", action="store_true", help="只写 narad，不初始化编排会话")
    p.add_argument("--yes", action="store_true", help="跳过人工确认，直接落库")

    p = sub.add_parser("import-image", parents=[common], help="导入聊天截图（需 RapidOCR）")
    p.add_argument("--name", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--channel", choices=["wecom", "wechat"], default="")
    p.add_argument("--key", default="")
    p.add_argument("--source", default="截图导入")
    p.add_argument("--no-session", action="store_true")
    p.add_argument("--yes", action="store_true", help="跳过人工确认，直接落库")

    p = sub.add_parser("imports", parents=[common], help="查看存量导入待确认队列")
    p.add_argument("--status", default="pending", help="pending/approved/rejected/all")

    p = sub.add_parser("import-approve", parents=[common], help="确认一条存量导入")
    p.add_argument("import_id", type=int)

    p = sub.add_parser("import-reject", parents=[common], help="丢弃一条存量导入")
    p.add_argument("import_id", type=int)

    p = sub.add_parser("kb-import", parents=[common], help="导入知识库资料（M13）")
    p.add_argument("--file", default="", help="本地文件：txt/md/csv/docx/pdf/html")
    p.add_argument("--url", default="", help="在线资料网址")
    p.add_argument("--topic", default="", choices=["", "产品", "价格", "案例", "异议", "其他"])
    p.add_argument("--yes", action="store_true", help="跳过人工确认，直接入库")

    p = sub.add_parser("kb-list", parents=[common], help="查看知识库待确认/已入库条目")
    p.add_argument("--status", default="pending", help="pending/approved/rejected/all")

    p = sub.add_parser("kb-approve", parents=[common], help="确认一条知识库条目")
    p.add_argument("knowledge_id", type=int)

    p = sub.add_parser("kb-reject", parents=[common], help="丢弃一条知识库条目")
    p.add_argument("knowledge_id", type=int)

    p = sub.add_parser("kb-approve-all", parents=[common], help="确认全部待确认知识库条目")

    p = sub.add_parser("kb-search", parents=[common], help="检索知识库")
    p.add_argument("--query", required=True)
    p.add_argument("--topic", default="", choices=["", "产品", "价格", "案例", "异议", "其他"])
    p.add_argument("--limit", type=int, default=5)

    p = sub.add_parser("merge", parents=[common], help="人工确认后合并两个客户（M2）")
    p.add_argument("--source", required=True, help="被合并客户 ID 或姓名")
    p.add_argument("--target", required=True, help="保留客户 ID 或姓名")

    p = sub.add_parser("roleplay", parents=[common], help="销售陪练（M11）")
    p.add_argument("--scenario", default="", help="场景序号/ID/名称，留空取第一个")
    p.add_argument("--difficulty", default="基础", choices=["基础", "进阶", "困难"])
    p.add_argument("--list", action="store_true", help="只列出陪练场景")

    p = sub.add_parser("acceptance", parents=[common], help="按金标准集验收 stage/intent（M3）")
    p.add_argument("--file", required=True, help="金标准集 JSONL 路径")
    p.add_argument("--min-accuracy", type=float, default=0.9, help="最低一致率")
    p.add_argument("--max-false-positive", type=float, default=0.1, help="真买误判率上限")

    p = sub.add_parser("check-config", parents=[common], help="检查配置与模型连接方式")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {
        "init": cmd_init,
        "demo": cmd_demo,
        "serve": cmd_serve,
        "ingest": cmd_ingest,
        "tick": cmd_tick,
        "pending": cmd_pending,
        "approve": cmd_approve,
        "reject": cmd_reject,
        "takeover": cmd_takeover,
        "won": cmd_won,
        "lost": cmd_lost,
        "attribution": cmd_attribution,
        "heartbeat": cmd_heartbeat,
        "stats": cmd_stats,
        "opening": cmd_opening,
        "call-script": cmd_call_script,
        "log-call": cmd_log_call,
        "import-transcript": cmd_import_transcript,
        "import-image": cmd_import_image,
        "imports": cmd_imports,
        "import-approve": cmd_import_approve,
        "import-reject": cmd_import_reject,
        "kb-import": cmd_kb_import,
        "kb-list": cmd_kb_list,
        "kb-approve": cmd_kb_approve,
        "kb-reject": cmd_kb_reject,
        "kb-approve-all": cmd_kb_approve_all,
        "kb-search": cmd_kb_search,
        "merge": cmd_merge,
        "roleplay": cmd_roleplay,
        "acceptance": cmd_acceptance,
        "check-config": cmd_check_config,
    }
    return handlers[args.command](args)


# ---------------- 命令 ----------------
def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.config or "config.json")
    if path.exists() and not args.force:
        cfg = Config.load(path)
        print(f"配置已存在：{path}（如需覆盖请加 --force）")
    else:
        cfg = Config()
        cfg.save(path)
        print(f"已生成配置：{path}")
    cfg.ensure_dirs()
    Store(cfg.state_db).close()
    NaradAdapter(cfg.narad_path)
    print(f"状态库：{cfg.state_db}")
    print(f"narad 库：{cfg.narad_path}")
    print(f"桥接目录：{cfg.bridge_dir}")
    print("下一步：python -m copilot.cli demo（离线演示）或 python -m copilot.cli serve")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    cfg = Config()
    cfg.data_dir = str(Path("data") / "demo")
    cfg.narad_db = str(Path(cfg.data_dir) / "narad.db")
    cfg.bridge_dir = str(Path(cfg.data_dir) / "bridge")
    cfg.notify.dry_run = True
    if args.reset and Path(cfg.data_dir).exists():
        shutil.rmtree(cfg.data_dir, ignore_errors=True)
    cfg.ensure_dirs()

    orch = Orchestrator(cfg, notifier=Notifier(cfg))
    channel = MockChannel("wecom")
    orch.register_channel(channel)

    texts = args.text or [
        "你好，我们在找工业传感器",
        "要 500 个，月底前要",
        "交期多久？可以先寄样品吗",
    ]
    for text in texts:
        channel.push(text, args.key, args.name)

    print("=== 演示：收到客户消息 ===")
    for text in texts:
        print(f"客户：{text}")

    for msg in channel.poll():
        orch.ingest(msg)
    handled = orch.process_pending(force=True)

    for result in handled:
        if result.customer_id is None:
            continue
        session = orch.store.get_session(result.customer_id) or {}
        print("\n=== 决策结果 ===")
        print(f"客户：{session.get('display_name')}（{session.get('channel')}:{session.get('customer_key')}）")
        print(f"阶段：{session.get('stage')} ｜ 意图：{session.get('intent')} "
              f"｜ 温度：{session.get('temperature')} ｜ 模式：{session.get('mode')}")
        if result.decision:
            print(f"三面旗帜：预算={result.decision.budget_flag} "
                  f"时间={result.decision.timeline_flag} 决策人={result.decision.authority_flag}")
            signals = result.decision.signals or []
            if signals:
                print("信号：" + "，".join(str(s) for s in signals))
        if result.plan:
            print(f"动作：{result.plan.action_type}（人工确认后发送 / {result.plan.priority}）")
            print(f"理由：{result.plan.reason}")
        if result.guard:
            print(f"门控：{result.guard.decision} {result.guard.reasons}")
        print(f"状态：{result.status} ｜ {result.message}")
        if result.reply_text:
            print(f"话术：{result.reply_text}")
        if result.pending_id:
            print(f"待确认编号：{result.pending_id}（python -m copilot.cli pending 查看）")

    print("\n=== 人工确认 ===")
    pending_count = sum(1 for r in handled if r.status == "pending")
    print(f"进入「待人工确认」的会话：{pending_count} 条，本版本不代发任何消息")

    stats = orch.stats()
    print("\n=== 统计 ===")
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    cfg.ensure_dirs()
    orch = _orchestrator(cfg, bridge=True)
    heartbeat = Heartbeat(cfg, orch.store, Notifier(cfg), orch)
    stop = threading.Event()

    if args.tick_seconds > 0:
        def loop() -> None:
            while not stop.is_set():
                try:
                    orch.run_once()
                except Exception as exc:
                    print(f"[巡检] 消息处理异常：{exc}")
                try:
                    heartbeat.run()
                except Exception as exc:
                    print(f"[巡检] 心跳异常：{exc}")
                stop.wait(max(1, args.tick_seconds))

        threading.Thread(target=loop, daemon=True, name="copilot-tick").start()
        print(f"自动巡检：每 {args.tick_seconds} 秒")

    workbench = Workbench(
        cfg, orch, host=args.host, port=args.port, config_path=args.config
    )
    try:
        workbench.serve_forever()
    finally:
        stop.set()
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg)
    orch.register_channel(MockChannel(args.channel))
    key = args.key or args.name or f"{args.channel}-test"
    result = orch.ingest(
        IncomingMessage(
            channel=args.channel,
            customer_key=key,
            text=args.text,
            customer_name=args.name,
            msg_type=args.type,
        )
    )
    handled = orch.process_pending(force=True)
    print(json.dumps(
        {
            "ingested": _result_dict(result),
            "handled": [_result_dict(r) for r in handled],
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


def cmd_tick(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    run = orch.run_once()
    created = [] if args.no_heartbeat else Heartbeat(
        cfg, orch.store, Notifier(cfg), orch
    ).run()
    print(json.dumps({"run": run, "heartbeat_tasks": created}, ensure_ascii=False, indent=2))
    return 0


def cmd_pending(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    store = Store(cfg.state_db)
    try:
        print(json.dumps(store.list_pending(), ensure_ascii=False, indent=2))
    finally:
        store.close()
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    print(json.dumps(_result_dict(orch.approve_pending(args.id, args.text)), ensure_ascii=False, indent=2))
    return 0


def cmd_reject(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    print(json.dumps(_result_dict(orch.reject_pending(args.id, args.note)), ensure_ascii=False, indent=2))
    return 0


def cmd_takeover(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    on = orch.takeover(args.customer, not args.off)
    print(f"客户 {args.customer} 人工接管：{'开' if on else '关'}")
    return 0


def cmd_won(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    orch.mark_won(args.customer, amount=args.amount, deal_date=args.date, note=args.note)
    print(f"客户 {args.customer} 已标记成交，金额 {args.amount:g} 元")
    return 0


def cmd_lost(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    orch.mark_lost(args.customer, reason=args.reason, note=args.note)
    print(f"客户 {args.customer} 已标记战败：{args.reason or args.note or '未说明'}")
    return 0


def cmd_attribution(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    payload = {
        "outcome": orch.store.outcome_summary(days=30),
        "variants": orch.store.script_variant_stats(),
        "objections": orch.store.objection_stats(),
        "recent": orch.store.list_outcomes(days=30)[:20],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_heartbeat(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    created = Heartbeat(cfg, orch.store, Notifier(cfg), orch).run()
    print(json.dumps({"tasks": created}, ensure_ascii=False, indent=2))
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    sessions = [
        {
            "customer_id": s["customer_id"],
            "name": s.get("display_name"),
            "stage": s.get("stage"),
            "temperature": s.get("temperature"),
            "mode": s.get("mode"),
            "intent": s.get("intent"),
            "next_followup": s.get("next_followup"),
            "takeover": bool(s.get("takeover")),
            "won": bool(s.get("won")),
            "lost": bool(s.get("lost")),
            "deal_amount": float(s.get("deal_amount") or 0),
            "deal_date": s.get("deal_date") or "",
            "lost_reason": s.get("lost_reason") or "",
            "script_variant": s.get("script_variant") or "",
        }
        for s in orch.store.list_sessions(include_won=True)
    ]
    print(json.dumps({"stats": orch.stats(), "sessions": sessions}, ensure_ascii=False, indent=2))
    return 0


def cmd_opening(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    print(orch.opening(args.customer))
    return 0


def cmd_call_script(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    cid = orch.resolve_customer_ref(args.customer)
    if cid is None:
        print(f"未找到客户：{args.customer}")
        return 1
    script = orch.call_script(cid, reason=args.reason)
    print(json.dumps({"customer_id": cid, "script": script}, ensure_ascii=False, indent=2))
    return 0


def cmd_log_call(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    cid = orch.resolve_customer_ref(args.customer)
    if cid is None:
        print(f"未找到客户：{args.customer}")
        return 1
    occurred_at = None
    if args.at:
        try:
            occurred_at = datetime.fromisoformat(args.at)
        except ValueError:
            print(f"时间格式不正确：{args.at}")
            return 1
    orch.log_call(
        cid,
        args.summary,
        outcome=args.outcome,
        duration_min=args.duration,
        occurred_at=occurred_at,
    )
    print(f"客户 {cid} 通话纪要已回写")
    return 0


def cmd_import_transcript(args: argparse.Namespace) -> int:
    text = args.text
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8-sig")
    if not text.strip():
        print("请通过 --file 或 --text 提供聊天记录")
        return 2
    return _run_import(args, args.name, text)


def cmd_import_image(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    cfg.ensure_dirs()
    store = Store(cfg.state_db)
    try:
        importer = Importer(cfg, store=store)
        result = importer.import_file(
            args.name,
            args.file,
            confirm=bool(getattr(args, "yes", False)),
            channel=args.channel,
            customer_key=args.key,
            source=args.source,
            init_session=not args.no_session,
        )
    except ImporterError as exc:
        print(f"导入失败：{exc}")
        return 1
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("pending"):
        print(
            f"\n已进入待确认队列（id={result['import_id']}），确认后才会写入客户库：\n"
            f"  python -m copilot.cli import-approve {result['import_id']}"
        )
    return 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    try:
        report = evaluate(load_gold(args.file))
    except AcceptanceError as exc:
        print(f"验收失败：{exc}")
        return 1
    verdict = summarize(report, args.min_accuracy, args.max_false_positive)
    print(json.dumps({**report, **verdict}, ensure_ascii=False, indent=2))
    return 0 if verdict["pass"] else 1


def cmd_check_config(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    print(json.dumps(
        {
            "config_file": args.config or "config.json（或 COPILOT_CONFIG）",
            "data_dir": cfg.data_dir,
            "state_db": str(cfg.state_db),
            "narad_db": str(cfg.narad_path),
            "bridge_dir": cfg.bridge_dir,
            "provider": type(orch.provider).__name__,
            "fake_model": bool(cfg.models.use_fake),
        },
        ensure_ascii=False,
        indent=2,
    ))
    if cfg.models.use_fake:
        print("提示：当前为 Fake 模型（离线演示）。接入真实模型请设置 models.use_fake=false 并填写 base_url/api_key。")
    return 0


# ---------------- 工具 ----------------
def _orchestrator(cfg: Config, bridge: bool = False) -> Orchestrator:
    orch = Orchestrator(cfg, notifier=Notifier(cfg))
    if bridge:
        for adapter in build_channels(cfg):
            orch.register_channel(adapter)
    return orch


def _run_import(args: argparse.Namespace, name: str, text: str) -> int:
    cfg = Config.load(args.config)
    cfg.ensure_dirs()
    store = Store(cfg.state_db)
    try:
        importer = Importer(cfg, store=store)
        result = importer.import_text(
            name,
            text,
            channel=args.channel,
            customer_key=args.key,
            source=args.source,
            init_session=not args.no_session,
            confirm=bool(getattr(args, "yes", False)),
        )
    except ImporterError as exc:
        print(f"导入失败：{exc}")
        return 1
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("pending"):
        print(
            f"\n已进入待确认队列（id={result['import_id']}），确认后才会写入客户库：\n"
            f"  python -m copilot.cli import-approve {result['import_id']}"
        )
    return 0


def cmd_imports(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    cfg.ensure_dirs()
    store = Store(cfg.state_db)
    try:
        status = "" if args.status == "all" else args.status
        rows = store.list_imports(status)
    finally:
        store.close()
    if not rows:
        print("没有待确认的导入")
        return 0
    for row in rows:
        summary = row.get("summary") or {}
        norm = summary.get("normalized") or summary
        print(
            f"#{row['id']} {row['name']} | {row['status']} | {row['created_at']} | "
            f"{row['messages']} 条"
        )
        print(
            f"   阶段={norm.get('stage')} 意向={norm.get('intent')} "
            f"温度={norm.get('temperature')} 摘要={str(norm.get('summary') or '')[:60]}"
        )
    return 0


def cmd_import_approve(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    cfg.ensure_dirs()
    store = Store(cfg.state_db)
    try:
        result = Importer(cfg, store=store).commit(args.import_id)
    except ImporterError as exc:
        print(f"确认失败：{exc}")
        return 1
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_import_reject(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    cfg.ensure_dirs()
    store = Store(cfg.state_db)
    try:
        ok = Importer(cfg, store=store).reject(args.import_id)
    finally:
        store.close()
    print("已丢弃" if ok else "未找到可丢弃的导入")
    return 0 if ok else 1


def cmd_kb_import(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    store = Store(cfg.state_db)
    kb = KnowledgeBase(store)
    try:
        if args.url:
            result = kb.import_url(args.url, confirm=args.yes, topic=args.topic)
        elif args.file:
            result = kb.import_file(args.file, confirm=args.yes, topic=args.topic)
        else:
            print("需要 --file 或 --url")
            return 1
    except KnowledgeError as exc:
        print(f"导入失败：{exc}")
        return 1
    finally:
        store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_kb_list(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    store = Store(cfg.state_db)
    try:
        status = "" if args.status in ("", "all") else args.status
        items = store.list_knowledge(status)
    finally:
        store.close()
    print(json.dumps(items, ensure_ascii=False, indent=2))
    return 0


def cmd_kb_approve(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    store = Store(cfg.state_db)
    try:
        ok = KnowledgeBase(store).approve(args.knowledge_id)
    finally:
        store.close()
    print("已入库" if ok else "未找到待确认条目")
    return 0 if ok else 1


def cmd_kb_reject(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    store = Store(cfg.state_db)
    try:
        ok = KnowledgeBase(store).reject(args.knowledge_id)
    finally:
        store.close()
    print("已丢弃" if ok else "未找到待确认条目")
    return 0 if ok else 1


def cmd_kb_approve_all(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    store = Store(cfg.state_db)
    try:
        count = KnowledgeBase(store).approve_all()
    finally:
        store.close()
    print(f"已入库 {count} 条")
    return 0


def cmd_kb_search(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    store = Store(cfg.state_db)
    try:
        hits = KnowledgeBase(store).search(args.query, args.topic, args.limit)
    finally:
        store.close()
    print(json.dumps(hits, ensure_ascii=False, indent=2))
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    source = orch.resolve_customer_ref(args.source)
    target = orch.resolve_customer_ref(args.target)
    if source is None:
        print(f"未找到被合并客户：{args.source}")
        return 1
    if target is None:
        print(f"未找到保留客户：{args.target}")
        return 1
    if not orch.merge_customers(source, target):
        print("合并失败：客户不存在或目标相同")
        return 1
    print(f"已将客户 {source} 合并进 {target}")
    return 0


def cmd_roleplay(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    orch = _orchestrator(cfg, bridge=True)
    coach = orch.roleplay
    scenarios = coach.scenarios()
    if args.list:
        for i, sc in enumerate(scenarios, 1):
            print(f"{i}. {sc['name']}（{sc['industry']}｜{sc['role']}）")
            print(f"   需求：{sc['need']}")
            print(f"   常见异议：{'、'.join(sc['objections'] or [])}")
        return 0
    view = coach.start(args.scenario, args.difficulty)
    active = view["active"]
    print(f"【销售陪练】{active['scenario']['name']} · {active['difficulty']}")
    print(f"场景：{active['scenario']['role']}｜{active['scenario']['need']}")
    print("输入你的回复；/finish 结束评分，/quit 退出。\n")
    for turn in active["turns"]:
        speaker = "你" if turn.get("role") == "sales" else "客户"
        print(f"{speaker}：{turn.get('text')}")
    while True:
        try:
            text = input("\n你：").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n已退出陪练")
            return 0
        if not text:
            continue
        if text in ("/finish", "/结束"):
            _print_roleplay_result(coach.finish()["active"])
            return 0
        if text in ("/quit", "/exit", "/退出"):
            print("已退出陪练")
            return 0
        try:
            view = coach.reply(text)
        except Exception as exc:  # noqa: BLE001
            print(f"陪练失败：{exc}")
            return 1
        print(f"客户：{view['active']['turns'][-1]['text']}")


def _print_roleplay_result(active: dict[str, Any]) -> None:
    result = active.get("result") or {}
    print(f"\n【评分】{result.get('total')} 分 · {result.get('level')}")
    for name, value in (result.get("scores") or {}).items():
        print(f"  {name}：{value}")
    strengths = result.get("strengths") or []
    if strengths:
        print("亮点：")
        for item in strengths:
            print(f"  · {item}")
    retraining = result.get("retraining") or []
    if retraining:
        print("复训任务：")
        for item in retraining:
            print(f"  · {item}")


def _result_dict(result: HandlingResult) -> dict[str, Any]:
    data: dict[str, Any] = {
        "status": result.status,
        "customer_id": result.customer_id,
        "pending_id": result.pending_id,
        "reply": result.reply_text,
        "message": result.message,
    }
    if result.decision:
        d = result.decision
        data["decision"] = {
            "stage": d.stage,
            "intent": d.intent,
            "confidence": d.confidence,
            "budget_flag": d.budget_flag,
            "timeline_flag": d.timeline_flag,
            "authority_flag": d.authority_flag,
            "signals": d.signals,
        }
    if result.guard:
        data["guard"] = {
            "decision": result.guard.decision,
            "reasons": result.guard.reasons,
            "matched": result.guard.matched,
        }
    if result.plan:
        data["plan"] = {
            "action_type": result.plan.action_type,
            "priority": result.plan.priority,
            "reason": result.plan.reason,
            "next_followup_at": result.plan.next_followup_at.isoformat(timespec="seconds")
            if result.plan.next_followup_at
            else None,
        }
    return data


if __name__ == "__main__":
    raise SystemExit(main())
