from pathlib import Path
import re
import sys

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app import studio_kb_store as store, studio_kb_sync as sync, studio_knowledge as kb
from app.store import create_project

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from migrate_knowledge_base import migrate


@pytest.fixture
def library(tmp_path, monkeypatch):
    baseline = store.load(kb.KNOWLEDGE)
    import copy
    book = copy.deepcopy(baseline)
    # Recreate the exact pre-migration sources, including original table/layout and line endings.
    for doc in store.DOCS:
        layout = book["documents"][doc]
        if "\n## Studio 维护条目\n\n" in layout:
            book["documents"][doc] = layout[:layout.index("\n## Studio 维护条目\n\n")]
        (tmp_path / (doc+".md")).write_bytes(store.render(book, doc).encode())
    monkeypatch.setattr(kb, "KNOWLEDGE", tmp_path)
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    return tmp_path


def test_full_migration_preserves_every_original_byte_and_is_idempotent(library):
    originals = {doc:(library/(doc+".md")).read_bytes() for doc in store.DOCS}
    assert any(t["target"]=="Lumi" for t in kb.handoff_context({})["glossary"])
    assert any(r["section"]=="Miu 小传" for r in kb.search_knowledge({},"Miu 小传"))
    assert sum(len(re.findall(b'<a id="',raw)) for raw in originals.values()) == 10
    first = store.build(library)
    for doc, raw in originals.items():
        assert store.render(first,doc).encode() == raw
    count = migrate(library)
    canonical = (library/store.FILENAME).read_bytes()
    assert count > 85 and migrate(library) == count and migrate(library,True) == count
    assert (library/store.FILENAME).read_bytes() == canonical
    assert (library/"thai-chinese.md").read_bytes().startswith(originals["thai-chinese"])
    assert b'PhantomAlias' not in canonical


def test_crud_promotion_metadata_and_interrupted_sync(library):
    migrate(library)
    app=FastAPI()
    app.include_router(sync.router)
    client=TestClient(app)
    create_project(dict(project_id="p",name="episode",document_revision=1,updated_at="now",
        segments=[],glossary=[{"source":"คำฉัน","target":"本期词","note":"本期译法"}]))
    prefix="/api/studio"
    query=client.get(prefix+"/kb/entries?q=Lumi&kind=person").json()
    assert query["entries"]
    body=dict(doc="thai-chinese",kind="term",revision=query["revision"],source="คำหนึ่ง",target="词一",aliases=["别名"],
        tags=["通用"],markdown="- **คำหนึ่ง**　示例 [来源](https://example.org/)")
    new=client.post(prefix+"/kb/entries",json=body).json()
    route=prefix+"/kb/entries/"+new["id"]
    assert client.put(route,json=body).status_code == 409
    response=client.put(route,json=body|{"revision":new["revision"],"voice_traits":"已核实的特征"})
    response.raise_for_status()
    assert "已核实的特征" in (library/"thai-chinese.md").read_text(encoding="utf8")
    assert kb.relevant_knowledge({"kb_tags":["LenaMiu"]},"别名")==[]
    assert any(r["target"]=="词一" for r in kb.relevant_knowledge({},"别名"))
    delrev=client.delete(route,params={"revision":response.json()["revision"]}).json()["revision"]
    data={"revision":delrev,"source":"คำฉัน","base_document_revision":1}
    promoted=client.post(prefix+"/projects/p/glossary/promote",json=data).json()["revision"]
    assert client.post(prefix+"/projects/p/glossary/promote",json=data|{"revision":promoted}).json()["revision"] == promoted
    assert client.patch(prefix+"/projects/p/meta",json={"base_document_revision":1,"kb_tags":["通用"],"episode_note":"本期"}).json()["project"]["kb_tags"] == ["通用"]
    (library/".knowledge-sync-pending").write_bytes(b"1")
    (library/"lenamiu.md").write_bytes(b"interrupted")
    assert "คำฉัน" in store.render(store.load(library),"lenamiu")
    migrate(library,True)


def test_project_override_and_three_independent_advisories(library):
    migrate(library)
    p={"glossary":[dict(source="ลูมี่",target="本期 Lumi",note="人工译过的整句不能导出")]}
    assert [r["target"] for r in kb.handoff_context(p)["glossary"] if r["source"]=="ลูมี่"]==["本期 Lumi"]
    shared=kb.handoff_context(p)
    assert "人工译过的整句不能导出" not in str(shared) and "14:30" not in str(shared)
    assert any("Gigi" in r["note"] for r in shared["profiles"])
    assert any("Toey" in r["name"] for r in shared["profiles"])
    cue=dict(source_text="ครับ แม่จีจี้ ลีน่า พ.ศ. ๒๕๖๙",speaker="Lena",zh_text="2026")
    assert set(kb.thai_risks(p,cue)) == {"thai_particle_gender_mismatch","homophone_watch","buddhist_era_year"}
    assert not kb.thai_risks(p,dict(source_text="ลีน่า",speaker="Lena",zh_text=""))
    assert kb.thai_risks({},dict(source_text="หนาว",zh_text="")) == ["homophone_watch"]
    assert cue["speaker"] == "Lena" and cue["zh_text"] == "2026"
