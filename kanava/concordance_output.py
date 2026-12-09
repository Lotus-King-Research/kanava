"""Compact presentation of native concordance hits for an agent's context."""

DOCUMENT_FIELDS = ("title_en", "title_bo", "edition", "edition_id", "work_id", "witness")
RESPONSE_FIELDS = ("corpus_revision", "source_revision", "indexed_documents")
TEST_FIELDS = ("id", "kind", "truncated")
EXCERPT_FIELDS = ("tibetan", "context_start", "match_span", "target_line_repeated")


def compact_concordance(result):
    documents, file_indices, tests = [], {}, []
    hidden_tests = {}
    repository_url = None
    corpora = result.get("corpora", [])
    corpus_indices = {corpus["corpus_revision"]: index for index, corpus in enumerate(corpora)}
    for test in result["tests"]:
        if not test["hits"]:
            status = "match_found" if test["match_found"] else "no_match"
            if test["truncated"]:
                status += "_truncated"
            hidden_tests.setdefault(status, []).append(test["id"])
            continue
        excerpts = []
        for hit in test["hits"]:
            pin, locator = hit["pin"], hit["locator"]
            path, sha = pin["path"], pin["document_sha256"]
            identity = pin["corpus_revision"], path, sha
            if identity not in file_indices:
                metadata = locator["metadata"]
                document = {key: metadata[key] for key in DOCUMENT_FIELDS if key in metadata}
                document.update(path=path, sha256=sha)
                if corpora:
                    document["corpus"] = corpus_indices[pin["corpus_revision"]]
                elif locator["file_url"]:
                    repository_url = "/".join(locator["file_url"].split("/", 5)[:5])
                file_indices[identity] = len(documents)
                documents.append(document)
            excerpt = {key: hit[key] for key in EXCERPT_FIELDS if key in hit}
            if hit["relation"] != "corpus_parallel":
                excerpt["relation"] = hit["relation"]
            excerpt.update(
                document=file_indices[identity], lines=[locator["first_line"], locator["last_line"]]
            )
            pages = [locator["first_source_page"], locator["last_source_page"]]
            if any(pages):
                excerpt["pages"] = pages
            if hit.get("cues"):
                excerpt["matched_cues"] = [cue["text"] for cue in hit["cues"]]
            focal_changes = [
                {"target": change["source_text"], "witness": change["corpus_text"]}
                for change in hit.get("changes", [])
                if change["touches_focus"]
            ]
            if focal_changes:
                excerpt["focal_changes"] = focal_changes
            excerpts.append(excerpt)
        compact_test = {key: test[key] for key in TEST_FIELDS} | {"hits": excerpts}
        if test.get("complementary"):
            compact_test["complementary"] = True
        tests.append(compact_test)
    compact = {key: result[key] for key in RESPONSE_FIELDS} | {"documents": documents, "tests": tests}
    if result["scope"]:
        compact["scope"] = result["scope"]
    if result["source"]["text_version_id"]:
        compact["source"] = result["source"]
    if result.get("source_records"):
        compact["source_records"] = result["source_records"]
    if repository_url:
        compact["repository_url"] = repository_url
    if corpora:
        compact["corpora"] = corpora
    if hidden_tests:
        compact["tests_without_displayed_hits"] = hidden_tests
    return compact
