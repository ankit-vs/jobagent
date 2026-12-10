from jobagent.browser.saved_jobs import Tab, parse_row, parse_tabs, saved_tab_state


def raw(**kw):
    base = {"id": "1000000001", "titleText": "", "lines": [], "easy": False}
    base.update(kw)
    return base


def test_parse_typical_card():
    job = parse_row(
        raw(
            titleText="Senior GenAI Engineer\nSenior GenAI Engineer",
            lines=[
                "Senior GenAI Engineer",
                "Senior GenAI Engineer",
                "Acme Corp",
                "Bengaluru, Karnataka, India (Hybrid)",
                "Saved 2 days ago",
                "Apply",
            ],
        )
    )
    assert job is not None
    assert job.title == "Senior GenAI Engineer"
    assert job.company == "Acme Corp"
    assert job.location == "Bengaluru, Karnataka, India (Hybrid)"
    assert job.linkedin_url == "https://www.linkedin.com/jobs/view/1000000001/"
    assert not job.easy_apply


def test_parse_company_dot_location_and_verification_suffix():
    job = parse_row(
        raw(
            titleText="AI Lead with verification",
            lines=["AI Lead with verification", "Globex · Remote", "Promoted", "Easy Apply"],
            easy=True,
        )
    )
    assert job.title == "AI Lead"
    assert (job.company, job.location) == ("Globex", "Remote")
    assert job.easy_apply


def test_noise_lines_never_become_company():
    job = parse_row(
        raw(
            titleText="Engineer",
            lines=["Engineer", "Actively recruiting", "Viewed", "Initech", "Pune", "3 days ago"],
        )
    )
    assert (job.company, job.location) == ("Initech", "Pune")


def test_title_falls_back_to_first_line_and_missing_title_skipped():
    assert parse_row(raw(lines=["Fallback Title", "Co"])).title == "Fallback Title"
    assert parse_row(raw(lines=[])) is None
    assert parse_row({"id": "", "lines": ["x"]}) is None


def test_raw_text_is_bounded():
    job = parse_row(raw(titleText="T", lines=["T"] + [f"line {i} " * 10 for i in range(40)]))
    assert len(job.raw_text) <= 600


def test_parse_tabs_and_saved_state():
    tabs = parse_tabs(
        [
            {"text": "Saved · 102", "selected": True},
            {"text": "In Progress · 43", "selected": False},
            {"text": "Applied · 131", "selected": False},
            {"text": "Interview · 0", "selected": False},
            {"text": "Archived", "selected": False},
            {"text": "Something else", "selected": False},
        ]
    )
    assert [t.name for t in tabs] == ["Saved", "In Progress", "Applied", "Interview", "Archived"]
    assert tabs[0] == Tab("Saved", 102, True)
    assert tabs[3].count == 0 and tabs[4].count is None
    saved, active = saved_tab_state(tabs)
    assert saved.count == 102 and active


def test_saved_not_active_when_another_tab_selected_or_none():
    t = parse_tabs(
        [{"text": "Saved · 5", "selected": False}, {"text": "Applied · 9", "selected": True}]
    )
    assert saved_tab_state(t) == (t[0], False)
    both = parse_tabs(
        [{"text": "Saved · 5", "selected": True}, {"text": "Applied · 9", "selected": True}]
    )
    assert saved_tab_state(both)[1] is False  # ambiguous: refuse
    none = parse_tabs([{"text": "Saved · 5", "selected": False}])
    assert saved_tab_state(none)[1] is False
    assert saved_tab_state([]) == (None, False)


def test_thousands_separator_in_count():
    assert parse_tabs([{"text": "Saved · 1,204", "selected": True}])[0].count == 1204


def test_doubled_hidden_text_is_collapsed():
    from jobagent.browser.saved_jobs import _undouble

    assert _undouble("Role 0Role 0") == "Role 0"
    assert _undouble("Senior Engineer Senior Engineer") == "Senior Engineer"
    assert _undouble("Data Data Engineer") == "Data Data Engineer"  # not an exact doubling
    assert _undouble("AA") == "A" and _undouble("") == "" and _undouble("abc") == "abc"
    job = parse_row(raw(titleText="Role 0Role 0 with verification", lines=["Role 0Role 0", "Co"]))
    assert job.title == "Role 0" and job.company == "Co"


def test_real_glued_card_text_from_user_snapshot():
    cases = [
        (
            "Senior AI Engineer - Applied Intelligence (Verified job)Senior AI Engineer - Applied "
            "Intelligence Fusion5 · Auckland, New Zealand (Hybrid)Posted 1d ago",
            (
                "Senior AI Engineer - Applied Intelligence",
                "Fusion5",
                "Auckland, New Zealand (Hybrid)",
            ),
        ),
        (
            "Lead Commercial Data & AI/ML Specialist (Verified job)Lead Commercial Data & AI/ML "
            "Specialist Novo Nordisk · Bengaluru EastPosted 1w ago",
            ("Lead Commercial Data & AI/ML Specialist", "Novo Nordisk", "Bengaluru East"),
        ),
        (
            "Applied AI Engineer (Verified job)Applied AI Engineer AssemblyAI · London (Remote)Reposted 5d ago",
            ("Applied AI Engineer", "AssemblyAI", "London (Remote)"),
        ),
        (
            "Data Scientist Data Scientist Acme Corp · Pune (Hybrid)Posted 2d ago",
            ("Data Scientist", "Acme Corp", "Pune (Hybrid)"),
        ),
    ]
    for text, (title, company, location) in cases:
        job = parse_row(raw(titleText=text, lines=[text]))
        assert (job.title, job.company, job.location) == (title, company, location)


def test_glued_card_without_verified_marker_and_no_space_between_repeats():
    # seen live: the title repeat is glued to the first copy with no space ("...AISr Backend...")
    text = "Sr Backend Engineer - AISr Backend Engineer - AISigNoz · India (Remote)Posted 4mo ago"
    job = parse_row(raw(titleText=text, lines=[text]))
    assert (job.title, job.company, job.location) == (
        "Sr Backend Engineer - AI",
        "SigNoz",
        "India (Remote)",
    )
