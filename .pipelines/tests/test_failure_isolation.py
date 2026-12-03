from deploy import run_deployment
from deploy.gateway import RefreshResult
from fakes import FakeFabricGateway


def _two_projects(repo) -> FakeFabricGateway:
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_report("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Anagrafica Clienti PEP")
    repo.add_semantic_model("Finance", "Bilancio", "Bilancio")
    repo.add_report("Finance", "Bilancio", "Bilancio", "Bilancio")
    repo.commit()
    return FakeFabricGateway(
        workspaces={
            "DS-T TEMPLATE": "ds-t-template-id",
            "RP-T TEMPLATE": "rp-t-template-id",
            "DS-T FINANCE": "ds-t-finance-id",
            "RP-T FINANCE": "rp-t-finance-id",
        },
        semantic_models={("ds-t-template-id", "Anagrafica Clienti PEP"): "pep-id", ("ds-t-finance-id", "Bilancio"): "bil-id"},
    )


def test_a_failing_project_does_not_stop_the_others_and_marks_the_run_failed(repo):
    gateway = _two_projects(repo)
    gateway.refresh_results["bil-id"] = RefreshResult("Failed", "Credentials are missing")

    summary = run_deployment("TEST", repo.root, gateway)

    assert not summary.succeeded
    outcomes = {(o.area, o.project): o for o in summary.projects}
    bilancio, pep = outcomes[("Finance", "Bilancio")], outcomes[("Template", "Anagrafica Cliente PEP")]
    assert not bilancio.succeeded
    assert "Credentials are missing" in (bilancio.error or "")
    assert pep.succeeded and pep.error is None
    assert ("rp-t-template-id", ("Report",)) in [(c.workspace_id, c.item_types) for c in gateway.publishes]


def test_the_report_records_what_a_failed_project_already_published_and_its_refresh_status(repo):
    gateway = _two_projects(repo)
    gateway.refresh_results["bil-id"] = RefreshResult("TimedOut")

    summary = run_deployment("TEST", repo.root, gateway)

    bilancio = next(o for o in summary.projects if o.project == "Bilancio")
    assert (bilancio.data_workspace, bilancio.report_workspace) == ("DS-T FINANCE", "RP-T FINANCE")
    assert [(i.name, i.item_type, i.id, i.refresh) for i in bilancio.items] == [("Bilancio", "SemanticModel", "bil-id", "TimedOut")]
    pep = next(o for o in summary.projects if o.project == "Anagrafica Cliente PEP")
    assert [(i.item_type, i.id, i.refresh) for i in pep.items] == [
        ("SemanticModel", "pep-id", "Completed"),
        ("Report", "Anagrafica Clienti PEP report id", None),
    ]


def test_the_summary_table_shows_every_project_item_and_outcome(repo):
    gateway = _two_projects(repo)
    gateway.refresh_results["bil-id"] = RefreshResult("Failed", "Credentials are missing")

    table = run_deployment("TEST", repo.root, gateway).to_table()

    lines = table.splitlines()
    assert [cell.strip() for cell in lines[0].split(" | ")] == ["Project", "Item", "Type", "Workspace", "Id", "Refresh", "Result"]
    rows = [[cell.strip() for cell in line.split(" | ")] for line in lines[2:]]
    assert ["Finance/Bilancio", "Bilancio", "SemanticModel", "DS-T FINANCE", "bil-id", "Failed"] == rows[0][:6]
    assert rows[0][6].startswith("FAILED: ") and "Credentials are missing" in rows[0][6]
    assert [row[:3] + row[5:] for row in rows[1:]] == [
        ["Template/Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "SemanticModel", "Completed", "OK"],
        ["Template/Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Report", "-", "OK"],
    ]


def test_a_project_that_fails_its_checks_is_listed_without_items(repo):
    gateway = _two_projects(repo)
    del gateway.workspaces["RP-T FINANCE"]

    summary = run_deployment("TEST", repo.root, gateway)

    rows = [line for line in summary.to_table().splitlines() if line.startswith("Finance/Bilancio")]
    assert len(rows) == 1 and "FAILED: Workspace 'RP-T FINANCE' was not found" in rows[0]
