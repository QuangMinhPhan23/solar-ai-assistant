from scripts.check import dash_check, find_dashes_in_file, find_dashes_in_text, project_text_files

EN_DASH = chr(0x2013)
EM_DASH = chr(0x2014)


def test_detects_both_dashes_with_positions():
    text = f"fine - hyphen\nbad {EN_DASH} here\nand {EM_DASH}"
    assert find_dashes_in_text(text) == [
        (2, 5, "en dash (U+2013)"),
        (3, 5, "em dash (U+2014)"),
    ]


def test_hyphens_and_minus_are_fine():
    assert find_dashes_in_text("a - b -- c, -1.5") == []


def test_binary_and_pdf_files_are_skipped(tmp_path):
    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"\x00\x01" + EN_DASH.encode())
    pdf = tmp_path / "spec.pdf"
    pdf.write_text(EN_DASH, encoding="utf-8")
    assert find_dashes_in_file(binary) == []
    assert find_dashes_in_file(pdf) == []


def test_text_file_is_flagged(tmp_path):
    path = tmp_path / "note.md"
    path.write_text(f"x {EM_DASH} y", encoding="utf-8")
    assert len(dash_check([path])) == 1


def test_repository_is_clean():
    assert dash_check(project_text_files()) == []
