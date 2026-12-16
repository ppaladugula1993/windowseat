from windowseat.ui.overlay import with_context


def test_context_names_the_window():
    assert with_context("Summarize this", "") == "Summarize this"
    asked = with_context("Summarize this", "Q3 plan.docx - Word")
    assert asked.startswith("Summarize this") and '"Q3 plan.docx - Word"' in asked
