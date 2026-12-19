"""Financial RAG — CLI 入口（Web UI 启动）

用法:
    python -m financial_rag.main web [--host 127.0.0.1] [--port 8000]

旧 CLI 子命令（pipeline/query/build/news/kline/analyze/score/slot/toolcall）
已随「数据管理 / 智能查询」能力下线（2026-12）。
"""
import argparse
import sys
import os

from financial_rag.core.factory import setup_environment


def main():
    parser = argparse.ArgumentParser(
        description="Financial RAG CLI",
    )

    sub = parser.add_subparsers(dest="command", help="命令")

    # web (default & primary)
    wp = sub.add_parser("web", help="启动 Web UI")
    wp.add_argument("--host", default="127.0.0.1")
    wp.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()

    # 初始化环境（建目录 + 可观测性）
    setup_environment()

    if args.command in (None, "web"):
        from financial_rag.web import main as web_main
        host = getattr(args, "host", "127.0.0.1")
        port = getattr(args, "port", 8000)
        os.environ["WEB_HOST"] = host
        os.environ["WEB_PORT"] = str(port)
        web_main()
        return

    parser.print_help()
    sys.exit(1)


if __name__ == "__main__":
    main()
