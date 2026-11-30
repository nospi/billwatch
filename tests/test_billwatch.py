import io
import zipfile

from billwatch import analyse, aph, clauses, docx

BILL = [
    "A Bill for an Act about examinations",
    "Contents",
    "Part 1—Preliminary\t1",
    "1\tShort title\t2",
    "126\tLimit on privilege against self-incrimination\t90",
    "1  Short title",
    "This Act is the Example Act 2026.",
    "Part 3—Examinations",
    "Division 6—Privileges",
    "126  Limit on privilege against self-incrimination",
    "(1) An individual is not excused from giving an answer on the ground that it might tend to incriminate the individual.",
    "Part 5—Search warrants",
    "157  Attorney-General may issue premises search warrants",
    "(1) The Attorney-General may issue a warrant in respect of premises.",
    "(2) The warrant may authorise the doing of anything to conceal the fact that a thing has been done under the warrant.",
    "Schedule 1—Amendments",
    "Crimes Act 1914",
    "12  After section 15",
    "Insert:",
    "15A  Protection of officers",
    "A person is not subject to civil or criminal liability for the conduct.",
    "13  Section 16",
    "Repeal the section.",
]


def test_split_skips_contents_and_tracks_location():
    cs = {c.ref: c for c in clauses.split(BILL)}
    assert list(cs) == ["cl 1", "cl 126", "cl 157", "Sch 1 item 12", "Sch 1 item 13"]
    assert "new s 15A" in cs["Sch 1 item 12"].heading
    assert cs["cl 126"].location == "Part 3, Division 6"
    assert cs["cl 157"].location == "Part 5"  # a new Part clears the Division
    assert cs["Sch 1 item 12"].location == "Sch 1, Crimes Act 1914"


def test_split_without_headings_returns_whole_document():
    assert [c.ref for c in clauses.split(["Just some text."])] == ["whole"]


def test_flags_cite_the_matching_clause():
    rules = analyse.load_rules()
    hits = analyse.flag(clauses.split(BILL), rules)
    found = {(h.rule, h.ref) for h in hits}
    assert ("self-incrimination", "cl 126") in found
    assert ("non-judicial-warrant", "cl 157") in found
    assert ("covert-powers", "cl 157") in found
    assert ("immunity", "Sch 1 item 12") in found
    assert not any(h.ref == "cl 1" for h in hits)


def test_rights_from_statement_of_compatibility():
    em = [
        "Explanatory memorandum",
        "Statement of Compatibility with Human Rights",
        "The Bill engages the right to privacy in article 17 of the ICCPR.",
        "The Bill may limit the right to privacy. The limitation is reasonable.",
        "The Bill promotes freedom of expression.",
    ]
    got = {r.name: r for r in analyse.rights(em)}
    assert got["Privacy"].limited and got["Privacy"].mentions == 2
    assert not got["Freedom of expression"].limited


def test_rights_none_engaged_and_missing_statement():
    none = [
        "Statement of Compatibility with Human Rights",
        "This Bill does not engage any of the applicable rights or freedoms.",
    ]
    assert analyse.rights(none) == []
    assert analyse.rights(["No statement here."]) is None


def test_score_counts_each_rule_once_plus_limited_rights():
    rules = analyse.load_rules()
    hits = [analyse.Hit("strict-liability", f"cl {n}", "", "", "") for n in range(5)]
    rights = [analyse.Right("Privacy", 3, True), analyse.Right("Work", 1, False)]
    assert analyse.score(hits, rules, rights) == 1 + 1


def test_docx_keeps_non_breaking_hyphens():
    xml = (
        '<w:document xmlns:w="w"><w:body>'
        "<w:p><w:r><w:t>Attorney</w:t><w:noBreakHyphen/><w:t>General</w:t></w:r></w:p>"
        '<w:p><w:r><w:t xml:space="preserve"> </w:t></w:r></w:p>'
        "<w:p><w:r><w:t>126</w:t><w:tab/><w:t>Heading</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    assert docx.paragraphs(buf.getvalue()) == ["Attorney-General", "126\tHeading"]


def test_parse_feed_reads_house_and_senate_ids():
    xml = b"""<rss><channel>
    <item><title>A Bill 2026</title>
      <link>https://parlinfo.aph.gov.au:443/x;query=Id%3A%22legislation%2Fbillhome%2Fr7454%22</link>
      <pubDate>Thu, 26 Nov 2026 09:01:37 +1100</pubDate></item>
    <item><title>B Bill 2026</title>
      <link>https://parlinfo.aph.gov.au:443/x;query=Id%3A%22legislation%2Fbillhome%2Fs1532%22</link>
      <pubDate>Wed, 25 Nov 2026 17:14:07 +1100</pubDate></item>
    </channel></rss>"""
    assert [i.id for i in aph.parse_feed(xml)] == ["r7454", "s1532"]


def test_parse_page_fields_progress_and_documents():
    page = """
    <h1></h1><h1>Example Bill 2026</h1>
    <dl><dt>Type</dt><dd>Private</dd><dt>Sponsor(s)</dt><dd>SMITH, Jane, MP</dd></dl>
    <p>Progress</p><p>House of Representatives</p>
    <p>Introduced and read a first time</p><p>23 Nov 2026</p>
    <p>Senate</p><p>Second reading moved</p><p>24 Nov 2026</p>
    <p>Assent</p><p>Act no</p><p>:</p><p>83</p><p>Year</p><p>:</p><p>2026</p><p>11 Sep 2026</p>
    <p>Documents and transcripts</p>
    <a href="https://p/legislation/bills/r1_first-reps/toc_word/a.docx;x">1</a>
    <a href="https://p/legislation/bills/r1_third-reps/toc_word/b.docx;x">3</a>
    <a href="https://p/legislation/ems/r1_ems_1/upload_word/Supp%20EM.docx;x">s</a>
    <a href="https://p/legislation/ems/r1_ems_2/upload_word/EM.docx;x">e</a>
    """
    p = aph.parse_page("r1", "u", page)
    assert p.title == "Example Bill 2026"
    assert p.fields["Sponsor(s)"] == "SMITH, Jane, MP"
    assert [(s.chamber, s.date) for s in p.progress] == [
        ("House of Representatives", "23 Nov 2026"),
        ("Senate", "24 Nov 2026"),
        ("Senate", "11 Sep 2026"),
    ]
    assert p.progress[-1].event == "Assent Act no: 83 Year: 2026"
    assert "third-reps" in p.bill_doc
    assert p.em_doc.endswith("/EM.docx;x")


def _chunks(pairs):
    import hashlib

    return [
        {
            "ref": r,
            "heading": h,
            "location": "",
            "text": t,
            "sha256": hashlib.sha256(f"{h}\n{t}".encode()).hexdigest(),
        }
        for r, h, t in pairs
    ]


def test_compare_finds_clause_changes_and_flag_changes():
    from billwatch import diff

    old = _chunks(
        [
            ("cl 1", "Short title", "This Act is the Example Act."),
            ("cl 2", "Warrants", "A judge may issue a warrant."),
            ("cl 3", "Repealed later", "Something."),
        ]
    )
    new = _chunks(
        [
            ("cl 1", "Short title", "This Act is the Example Act."),
            ("cl 2", "Warrants", "The Attorney-General may issue a warrant."),
            ("cl 4", "Protection", "A person is not subject to civil or criminal liability."),
        ]
    )
    cmp = diff.compare(old, new, analyse.load_rules())
    assert {(c.ref, c.kind) for c in cmp.changes} == {
        ("cl 2", "changed"),
        ("cl 4", "added"),
        ("cl 3", "removed"),
    }
    assert {(h.rule, h.ref) for h in cmp.gained} == {
        ("non-judicial-warrant", "cl 2"),
        ("immunity", "cl 4"),
    }
    assert cmp.lost == []


def test_word_diff_marks_insertions_and_cuts_context():
    from billwatch import diff

    old = " ".join(f"w{i}" for i in range(40)) + " a judge"
    new = " ".join(f"w{i}" for i in range(40)) + " the Attorney-General"
    out = diff.words(old, new, context=3)
    assert ("del", "a judge") in out and ("ins", "the Attorney-General") in out
    assert "…" in out[0][1]


def test_em_chunks_cut_at_headings():
    paras = [
        "Outline of the Bill",
        "This Bill does things. " * 5,
        "Clause 126",
        "It limits a privilege.",
    ]
    chunks = clauses.em_chunks(paras)
    assert [(c.ref, c.heading) for c in chunks] == [
        ("EM para 1", "Outline of the Bill"),
        ("EM para 3", "Clause 126"),
    ]


def test_versions_are_ordered_oldest_first():
    links = [
        "https://p/legislation/bills/r1_aspassed/toc_word/a.docx;x",
        "https://p/legislation/bills/r1_first-reps/toc_word/a.docx;x",
        "https://p/legislation/ems/r1_ems_9/upload_word/Supp%20EM.docx;x",
        "https://p/legislation/bills/r1_third-reps/toc_word/a.docx;x",
        "https://p/legislation/bills/r1_first-reps/toc_word/a.docx;x",
    ]
    got = [(v.kind, v.label) for v in aph._versions("r1", links)]
    assert got == [
        ("bill", "first-reps"),
        ("bill", "third-reps"),
        ("bill", "aspassed"),
        ("em", "Supp EM"),
    ]


def test_schedule_items_can_skip_numbers_but_inserted_sections_stay_inside():
    paras = [
        "1  Short title",
        "This Act is the Example Act.",
        "Schedule 1—Amendments",
        "Example Act 2000",
        "75  Section 2",
        "Repeal the section.",
        "76  Paragraph 28(2)(e)",
        "Repeal the paragraph.",
        "78  Paragraph 29(1)(b)",
        "Omit something.",
        "79  Section 33",
        "Repeal the section, substitute:",
        "33  Making declaration that actions do not need approval",
        "(1) The Minister may declare.",
        "80  Paragraph 31(c)",
        "Omit something else.",
    ]
    refs = [c.ref for c in clauses.split(paras)]
    assert refs == [
        "cl 1",
        "Sch 1 item 75",
        "Sch 1 item 76",
        "Sch 1 item 78",
        "Sch 1 item 79",
        "Sch 1 item 80",
    ]


def test_parse_inquiry_senate_fields_and_bill_links():
    page = """<html><head><meta content="Date referred: junk bId=r9999"></head><body>
    <a href="Result?bId=r1111">Sidebar bill</a>
    <p>Committee:</p><p>Legal and Constitutional Affairs Legislation Committee</p>
    <p>Date referred:</p><p>26 November 2026</p>
    <p>Submissions close:</p><p>06 January 2099</p>
    <p>Reporting date:</p><p>01 March 2099</p>
    <span>The Senate referred the <a href="Result?bId=r7574">Example Bill 2026</a></span>
    <a href="Result?bId=s1507"> </a>
    <p>Committee Secretariat contact:</p>
    <p>Inquiry Status</p><p>Upload Submission</p></body></html>"""
    url = "https://www.aph.gov.au/Parliamentary_Business/Committees/Senate/Legal/Example"
    inq = aph.parse_inquiry("k", url, page)
    assert inq.bills == ["r7574"]
    assert (inq.referred, inq.closes, inq.reports) == ("2026-11-26", "2099-01-06", "2099-03-01")
    assert inq.status == "Accepting Submissions (inferred)"
    assert inq.chamber == "Senate"


def test_parse_inquiry_joint_page_reads_dates_from_sentences():
    page = """<body><h1>Inquiry into privacy</h1>
    <p>Submissions are invited by 12 December 2099.</p>
    <p>The Committee will present its final report by 31 March 2100.</p>
    <p>Inquiry Status</p><p>Accepting Submissions</p></body>"""
    url = (
        "https://www.aph.gov.au/Parliamentary_Business/Committees/Joint/Public_Accounts_and_Audit/X"
    )
    inq = aph.parse_inquiry("k", url, page)
    assert (inq.closes, inq.reports, inq.status) == (
        "2099-12-12",
        "2100-03-31",
        "Accepting Submissions",
    )
    assert inq.committee == "Public Accounts and Audit"


def test_inquiry_links_use_the_bills_core_name():
    from billwatch import links

    titles = {
        "r7454": "Australian Criminal Intelligence Commission Bill 2026",
        "s1529": "Commonwealth Electoral Amendment Bill 2026",
        "r7563": "Cash is King Bill 2026",
    }
    review = "Review of the Australian Criminal Intelligence Commission Reform Package 2026"
    assert links.match_bills(review, titles) == ["r7454"]
    # A bare "... Amendment" stem is shared by many bills, so it must not link.
    other = "Commonwealth Electoral Amendment (Banning Fossil Fuel Donations) Bill 2026"
    assert links.match_bills(other, titles) == []
    assert links.match_bills("Cash is King Bill 2026", titles) == ["r7563"]


def test_derivative_use_rule_matches():
    rules = analyse.load_rules()
    c = [
        clauses.Clause(
            "cl 109",
            "Meaning of derivative material",
            "",
            ["Derivative material is evidence obtained as a result of compelled material."],
        )
    ]
    assert {h.rule for h in analyse.flag(c, rules)} >= {"derivative-use"}


def _chunk(ref, heading, location, text):
    return {"ref": ref, "heading": heading, "location": location, "text": text}


def test_in_short_new_law():
    from billwatch import in_short

    chunks = [_chunk("cl 1", "Short title", "", "This Act is the Example Commission Act 2026.")]
    chunks += [_chunk(f"cl {n}", "X", "Part 1", "Text.") for n in range(2, 9)]
    bill = {
        "type": "Government",
        "who": "Home Affairs",
        "status": "Before Senate",
        "progress": [
            {"chamber": "House of Representatives", "event": "Introduced", "date": "25 Mar 2026"}
        ],
    }
    text = " ".join(
        in_short.sentences(
            bill,
            chunks,
            "Before the Senate",
            [("covert-powers", 26), ("immunity", 6)],
            {"covert-powers": "powers that can be used in secret"},
        )
    )
    assert "makes a new law, the <cite class='act-name'>Example Commission Act 2026</cite>." in text
    assert "It has 8 clauses." in text and "Home Affairs portfolio" in text
    assert "introduced in the House of Representatives on 25 March 2026" in text
    assert "It is now before the Senate." in text
    assert "2 kinds of power, most about powers that can be used in secret." in text


def test_in_short_amending_private_repeal_and_law():
    from billwatch import in_short

    chunks = [
        _chunk("cl 1", "Short title", "", "This Act is the Example Amendment Act 2026."),
        _chunk("cl 2", "Commencement", "", "x"),
        _chunk("cl 3", "Schedules", "", "x"),
        _chunk("Sch 1 item 1", "Section 2", "Sch 1, Crimes Act 1914", "Repeal the section."),
        _chunk("Sch 1 item 2", "The whole of the Act", "Sch 1, Old Act 1990", "Repeal the Act."),
    ]
    bill = {
        "type": "Private",
        "who": "MCGRATH, Sen James",
        "status": "Act",
        "progress": [
            {"chamber": "Senate", "event": "Introduced", "date": "01 Jul 2026"},
            {"chamber": "Senate", "event": "Assent", "date": "11 Sep 2026"},
        ],
    }
    text = " ".join(
        in_short.sentences(bill, chunks, "Now law", [("secrecy", 2)], {"secrecy": "secrecy"})
    )
    assert "changes one law: the <cite class='act-name'>Crimes Act 1914</cite>." in text
    assert "It ends (repeals) the <cite class='act-name'>Old Act 1990</cite>." in text
    assert "It makes 2 changes, in 1 schedule." in text
    assert "Sen James McGrath brought it, as a private member's bill." in text
    assert "It became law on 11 September 2026." in text
    assert "clauses about 1 kind of power: secrecy." in text


def test_in_short_budget_and_short_new_law():
    from billwatch import in_short

    budget = [
        _chunk("cl 1", "Short title", "", "This Act is the Appropriation Act (No. 1) 2026-2027.")
    ]
    budget += [_chunk(f"cl {n}", "X", "", "Text.") for n in range(2, 14)]
    s = in_short.structure(budget)
    assert s["new_act"] == "Appropriation Act (No. 1) 2026-2027"
    text = " ".join(in_short.sentences({}, budget, "", [], {}))
    assert "It allows the government to spend money." in text
    short = [
        _chunk("cl 1", "Short title", "", "This Act is the Australia Day Act 2025."),
        _chunk("cl 2", "Commencement", "", "x"),
        _chunk("cl 3", "Australia Day", "", "x"),
    ]
    assert in_short.structure(short)["new_act"] == "Australia Day Act 2025"


def test_headings_skip_contents_inserted_parts_and_mark_generic():
    paras = [
        "Contents",
        "Schedule 1—Regulatory powers amendments\t3",
        "1  Short title",
        "This Act is the Example Act.",
        "Schedule 1—Regulatory powers amendments",
        "Example Act 2000",
        "1  After Part VI",
        "Insert:",
        "Part VIA—Regulatory powers",
        "Schedule 2—Amendments",
        "Part 1—Administrative inquiries",
        "1  Section 5",
        "Part 2—Application, saving and transitional provisions",
    ]
    got = [(h["kind"], h["num"], h["title"], h["generic"]) for h in clauses.headings(paras)]
    assert got == [
        ("Schedule", "1", "Regulatory powers amendments", False),
        ("Schedule", "2", "Amendments", True),
        ("Part", "1", "Administrative inquiries", False),
        ("Part", "2", "Application, saving and transitional provisions", True),
    ]
