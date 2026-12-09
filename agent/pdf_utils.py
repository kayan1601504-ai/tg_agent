def extract_text(path, max_pages: int = 3, max_chars: int = 3000) -> str:
    """بيقرا أول صفحات من الـ PDF. لو الملف سكان (صور) بيرجع نص فاضي."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        out = []
        total = 0
        for page in reader.pages[:max_pages]:
            t = page.extract_text() or ""
            out.append(t)
            total += len(t)
            if total >= max_chars:
                break
        return "\n".join(out)[:max_chars].strip()
    except Exception:
        return ""
