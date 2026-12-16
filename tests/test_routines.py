from windowseat import routines


def test_save_match_and_run(tmp_path):
    routines.save("Morning check", "check inbox and calendar",
                  ["Launch Outlook", "Approved: Let Windowseat use Outlook?", "Read the inbox"], tmp_path)
    kind, r = routines.match("run morning check", tmp_path)
    assert kind == "run" and r["steps"] == ["Launch Outlook", "Read the inbox"]
    assert routines.match("save this as evening wrap", tmp_path) == ("save", {"name": "evening wrap"})
    assert routines.match("run something unknown", tmp_path) is None
    assert [x["name"] for x in routines.names(tmp_path)] == ["Morning check"]
