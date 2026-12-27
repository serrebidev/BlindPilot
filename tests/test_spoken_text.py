"""A completed reply read aloud: no markdown marks, sentences kept apart."""

from markdown_rows import parse_response, spoken_text


def test_spoken_text_drops_marks_and_closes_a_leading_heading():
    text = "## What changed\n\nThe **upload** test failed, see [the log](https://x.test)."
    assert spoken_text(text) == ("What changed. The upload test failed, see the log.")


def test_spoken_text_names_a_code_block_instead_of_reading_it():
    text = "Try this:\n\n```python\nx = 1\ny = 2\n```\n\nThen run it."
    said = spoken_text(text)
    assert "Code block, Python, 2 lines." in said
    assert "x = 1" not in said


def test_spoken_text_can_leave_code_blocks_out_entirely():
    text = "Try this\n\n```python\nx = 1\n```\n\n    y = 2\n\nThen run it."
    assert spoken_text(text, code_blocks=False) == "Try this. Then run it."
    assert spoken_text("```python\nx = 1\n```", code_blocks=False) == ""


def test_spoken_text_reads_list_items_as_sentences():
    text = "- First item\n- Second item\n- Done already."
    assert spoken_text(text) == "First item. Second item. Done already."


def test_list_row_payload_carries_the_sentences():
    rows = parse_response("- First item\n- Second item", 1)
    assert [row.payload for row in rows[1:]] == ["First item.", "Second item."]
    assert [row.label for row in rows[1:]] == ["List: First item.", "List: Second item."]


def test_spoken_text_empty_reply_is_empty():
    assert spoken_text("") == ""
    assert spoken_text("   \n") == ""
