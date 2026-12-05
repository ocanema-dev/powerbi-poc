from deploy import run_deployment
from deploy.gateway import RefreshResult
from fakes import FakeFabricGateway, assert_failed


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


def _table_rows(table: str) -> list[str]:
    """The data rows of the summary table (after header and separator, before the error list)."""
    lines = table.splitlines()[2:]
    return lines[: lines.index("")] if "" in lines else lines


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
    rows = [[cell.strip() for cell in line.split(" | ")] for line in _table_rows(table)]
    assert ["Finance/Bilancio", "Bilancio", "SemanticModel", "DS-T FINANCE", "bil-id", "Failed"] == rows[0][:6]
    assert rows[0][6] == "FAILED (see below)"
    assert "Finance/Bilancio: Refresh of semantic model 'Bilancio' in workspace 'DS-T FINANCE' failed: Credentials are missing" in table
    assert [row[:3] + row[5:] for row in rows[1:]] == [
        ["Template/Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "SemanticModel", "Completed", "OK"],
        ["Template/Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Report", "-", "OK"],
    ]


def test_a_project_that_fails_its_checks_is_listed_without_items(repo):
    gateway = _two_projects(repo)
    del gateway.workspaces["RP-T FINANCE"]

    summary = run_deployment("TEST", repo.root, gateway)

    table = summary.to_table()
    rows = [line for line in _table_rows(table) if line.startswith("Finance/Bilancio")]
    assert len(rows) == 1 and rows[0].rstrip().endswith("FAILED (see below)")
    assert "Finance/Bilancio: Workspace 'RP-T FINANCE' was not found" in table


def test_long_multi_line_errors_stay_out_of_the_table_rows_and_are_listed_in_full_below_it(repo):
    gateway = _two_projects(repo)
    service_error = '{"error": {"code": "DMTS_DatasourceHasNoCredentialError",\n  "details": "' + "x" * 300 + '"}}'
    gateway.refresh_results["bil-id"] = RefreshResult("Failed", service_error)

    table = run_deployment("TEST", repo.root, gateway).to_table()

    rows = [line for line in _table_rows(table) if line.startswith("Finance/Bilancio")]
    assert len(rows) == 1 and len(rows[0]) < 250
    assert rows[0].rstrip().endswith("FAILED (see below)")
    assert table.endswith(f"Finance/Bilancio: Refresh of semantic model 'Bilancio' in workspace 'DS-T FINANCE' failed: {service_error}")


def test_a_project_that_fails_its_checks_shows_both_target_workspaces(repo):
    gateway = _two_projects(repo)
    del gateway.workspaces["RP-T FINANCE"]

    table = run_deployment("TEST", repo.root, gateway).to_table()

    row = next(line for line in _table_rows(table) if line.startswith("Finance/Bilancio"))
    assert "DS-T FINANCE, RP-T FINANCE" in row


def test_an_item_with_a_malformed_platform_file_fails_its_project_before_that_item_is_published(repo):
    gateway = _two_projects(repo)
    repo.write("Finance/Bilancio/Bilancio.Report/.platform", "{}")
    repo.commit("break report metadata")

    summary = run_deployment("TEST", repo.root, gateway, deploy_all=True)

    assert_failed(summary, r"'Bilancio\.Report/\.platform' has no metadata\.displayName")
    assert "rp-t-finance-id" not in {call.workspace_id for call in gateway.publishes}


def test_an_unexpected_error_keeps_its_type_in_the_project_error(repo):
    gateway = _two_projects(repo)

    def broken_refresh(workspace_id: str, model_id: str, timeout_seconds: int) -> RefreshResult:
        raise KeyError("value")

    gateway.refresh_semantic_model = broken_refresh  # type: ignore[method-assign]

    summary = run_deployment("TEST", repo.root, gateway)

    assert not summary.succeeded
    assert all((p.error or "").startswith("KeyError: ") for p in summary.projects)


def test_a_rejected_publish_reports_the_service_message_and_workspace_without_a_traceback(repo, capsys):
    gateway = _two_projects(repo)
    gateway.publish_errors["ds-t-finance-id"] = (
        "Failed to publish SemanticModel 'Bilancio': The caller does not have sufficient permissions"
    )

    summary = run_deployment("TEST", repo.root, gateway)

    failed = assert_failed(
        summary, r"Publishing SemanticModel to workspace 'DS-T FINANCE' failed: .*'Bilancio': The caller does not"
    )
    assert failed.project == "Bilancio"
    assert "Traceback" not in capsys.readouterr().err
