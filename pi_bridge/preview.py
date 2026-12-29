"""单次本机只读预览。不扩大项目副本、模型工具或写回权限。"""

import codecs
import os
import re
import stat
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from . import workspace

LIMIT = 5000
OFFICE = {".docx", ".xlsx", ".pptx"}
MAX_OFFICE = 32 * 1024**2
MAX_XML = 8 * 1024**2


def supported(path: Path) -> bool:
    name = Path(path.name)
    return workspace.allowed(name) or (
        name.suffix.lower() in OFFICE and workspace.allowed(name.with_suffix(".txt"))
    )


class TextTree(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("文档带有不支持的 XML 声明")


def office_text(stream, suffix: str) -> str:
    # 只解析正文 XML，不解包到磁盘，不解析外部链接、运行宏或计算公式。
    with zipfile.ZipFile(stream) as archive:
        remaining = MAX_XML

        def xml(name):
            nonlocal remaining
            info = archive.getinfo(name)
            remaining -= info.file_size
            if remaining < 0:
                raise ValueError("文档正文超过 8 MiB 解析限制，请导出为文本再读取")
            return ET.fromstring(
                archive.read(info), parser=ET.XMLParser(target=TextTree())
            )

        def text(node):
            return "".join(t.text or "" for t in node.findall(".//{*}t"))

        def sections():
            if suffix == ".docx":
                for paragraph in xml("word/document.xml").iterfind(".//{*}p"):
                    yield text(paragraph)
                return
            slides = suffix == ".pptx"
            prefix = "ppt/slides/slide" if slides else "xl/worksheets/sheet"
            parts = sorted(
                (int(m[1]), name)
                for name in archive.namelist()
                if (m := re.fullmatch(prefix + r"(\d+)\.xml", name))
            )
            if not parts:
                raise ValueError("没有找到文档正文")
            strings = []
            if not slides and "xl/sharedStrings.xml" in archive.namelist():
                strings = [
                    text(node) for node in xml("xl/sharedStrings.xml").findall("{*}si")
                ]
            for number, name in parts[:100]:
                doc = xml(name)
                yield f"幻灯片 {number}" if slides else f"工作表 {number}"
                if slides:
                    for paragraph in doc.iterfind(".//{*}p"):
                        yield text(paragraph)
                else:
                    for row in doc.iterfind(".//{*}row"):
                        cells = []
                        for cell in row.iterfind("{*}c"):
                            value = cell.findtext("{*}v", "")
                            if cell.get("t") == "s" and value.isdecimal():
                                value = strings[int(value)]
                            elif cell.get("t") == "inlineStr":
                                value = text(cell)
                            cells.append(value)
                        yield "\t".join(cells)
            if len(parts) > 100:
                yield "（仅解析前 100 个文档分片）"

        lines = []
        size = 0
        for line in sections():
            if line.strip():
                lines.append(line)
                size += len(line) + 1
                if size > LIMIT + 1:
                    break
        return "\n".join(lines)


def read(target) -> str:
    path = target.path
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or (info.st_dev, info.st_ino) != (target.device, target.inode)
        ):
            raise ValueError("文件已变化，请重新核对")
        suffix = path.suffix.lower()
        if suffix in OFFICE:
            if info.st_size > MAX_OFFICE:
                raise ValueError("Office 文件超过 32 MiB，请先拆分")
            try:
                body = office_text(stream, suffix)
            except (
                zipfile.BadZipFile,
                KeyError,
                IndexError,
                ET.ParseError,
                RuntimeError,
                NotImplementedError,
            ) as exc:
                raise ValueError(
                    "无法解析 Office 文档，请检查文件是否完整、加密或格式不符"
                ) from exc
        else:
            # 只读预览所需的前缀，大日志不再复制到项目沙箱。
            prefix = stream.read(4 * (LIMIT + 2))
            if b"\0" in prefix:
                raise ValueError("非 UTF-8 文本文件，无法预览")
            body = codecs.getincrementaldecoder("utf-8-sig")().decode(
                prefix, final=len(prefix) == info.st_size
            )
        if "PRIVATE " + "KEY-----" in body or "\x00" in body:
            raise ValueError("跳过非文本或私钥文件")
        return body[:LIMIT] + ("\n（仅显示前 5000 字）" if len(body) > LIMIT else "")
