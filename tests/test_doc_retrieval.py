from runtime_lab.llm_lab.rag_nucleo_docs import search


def test_retrieval_ignores_question_words_and_weak_matches(monkeypatch):
    monkeypatch.setattr(search, "load_index", lambda: {"chunks": [{"tokens": ["es", "storage"]}]})
    for query in ("qué es", "what is storage cluster lifecycle"):
        assert search.search(query)["results"] == []


def test_heading_breaks_equal_coverage_ties(monkeypatch):
    def chunk(name, heading):
        return {
            "tokens": ["reader", "profile"], "heading": heading, "file": name,
            "chunk_id": name, "text": "reader profile", "start_line": 1, "end_line": 2,
        }

    chunks = [chunk("a.md", "Example"), chunk("z.md", "Reader profile")]
    monkeypatch.setattr(search, "load_index", lambda: {"chunks": chunks})
    assert search.search("Reader profile", top_k=1)["results"][0]["file"] == "z.md"
