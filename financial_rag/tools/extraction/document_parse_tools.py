"""
Document Parse Tools — 非文本文档解析能力池

将 PDF 解析下沉为可注册的工具，供 IngestionAgent 通过 call_tool() 调用。

设计原则:
    1. 与 extraction_tools.py 对齐 — FunctionDef 注册
    2. 纯本地 (PDF) — PyMuPDF 解析，无需 LLM
    3. Confidence signaling — 每个结果标注 parse_type + _confidence

工具列表:
    - parse_pdf_file: 用 PyMuPDF 解析 PDF 为纯文本
"""
import logging
import os
from typing import Dict, Any, List

from financial_rag.tools.core import FunctionDef

logger = logging.getLogger(__name__)


# ===================== PDF 文本解析 =====================


def parse_pdf_file(pdf_path: str) -> Dict[str, Any]:
    """用 PyMuPDF 解析 PDF 文件为纯文本。

    逐页提取文字，按段落拼接，适合财报、研报等 PDF 文档的文本层摄取。

    Args:
        pdf_path: PDF 文件的本地路径
    """
    if not pdf_path or not os.path.isfile(pdf_path):
        return {"_confidence": "none", "_error": f"文件不存在: {pdf_path}"}

    try:
        import pymupdf
    except ImportError:
        logger.error("[parse_pdf_file] PyMuPDF 未安装，请运行: pip install PyMuPDF")
        return {"_confidence": "none", "_error": "PyMuPDF 未安装"}

    try:
        doc = pymupdf.open(pdf_path)
        pages_text = []
        for page_num, page in enumerate(doc, 1):
            t = page.get_text()
            if t.strip():
                pages_text.append(t.strip())
        doc.close()

        if not pages_text:
            return {
                "_confidence": "low",
                "_source": "pdf",
                "text": "",
                "page_count": doc.page_count if hasattr(doc, 'page_count') else 0,
                "original_file": os.path.basename(pdf_path),
                "_warning": "PDF 无文字内容（可能是纯图片 PDF）",
            }

        full_text = "\n\n".join(pages_text)
        return {
            "_confidence": "high",
            "_source": "pdf",
            "text": full_text,
            "page_count": len(pages_text),
            "char_count": len(full_text),
            "original_file": os.path.basename(pdf_path),
        }
    except Exception as e:
        logger.warning(f"[parse_pdf_file] PDF 解析失败 {pdf_path}: {e}")
        return {
            "_confidence": "none",
            "_error": f"解析失败: {e}",
            "original_file": os.path.basename(pdf_path),
        }


# ===================== FunctionDef 列表 =====================

DOCUMENT_PARSE_TOOLS: List[FunctionDef] = [
    FunctionDef(
        name="parse_pdf_file",
        description="用 PyMuPDF 解析 PDF 文件为纯文本。"
                    "逐页提取文字，适合财报、研报等 PDF 文档的文本层摄取。"
                    "当需要从 PDF 中提取文字内容时使用。",
        parameters={
            "type": "object",
            "properties": {
                "pdf_path": {
                    "type": "string",
                    "description": "PDF 文件的本地路径",
                },
            },
            "required": ["pdf_path"],
        },
        callback=parse_pdf_file,
        category="data",
        tags=["PDF", "文档解析", "文本提取", "PyMuPDF"],
    ),
]
