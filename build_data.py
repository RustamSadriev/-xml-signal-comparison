"""Воспроизвести текстовые входные данные из сохранённой истории ЛТМ."""
import csv
import hashlib
import importlib.util
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent
sys.path[:0] = [str(path) for path in (RESULTS / "iri_packages").glob("*.whl")]
from rdflib import Graph, RDF, RDFS, OWL, URIRef
from update_ltm import canonical, fingerprint, graph_lines, read_graph, rename, structure

CAT = RESULTS / "2026-11-26-ltm-mpsa-catalog"
COMMENTS = RESULTS / "2026-11-26-ltm-comments"
LTM = "http://company.classification/ltm#"


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def write_table(name, fields, rows):
    with (HERE / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    text = "# Первый кортеж задаёт названия полей. Далее идут строки данных.\n[\n"
    text += "    " + repr(tuple(fields)) + ",\n"
    text += "".join("    " + repr(tuple(str(row[field]) for field in fields)) + ",\n" for row in rows)
    (HERE / Path(name).with_suffix(".txt")).write_text(text + "]\n", encoding="utf-8")


def load_history_module():
    spec = importlib.util.spec_from_file_location("history", COMMENTS / "audit_history.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def build(early, later):
    target = read_graph(CAT / "set-1/LTM.owl")
    edges = defaultdict(set)
    for folder in ("2026-11-26-ltm-iri-step1", "2026-11-26-ltm-iri-step2",
                   "2026-11-26-ltm-iri-final", "2026-11-26-ltm-mpsa-catalog"):
        for path in (RESULTS / folder).glob("pairs*.txt"):
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                if line.strip():
                    old, new = line.split(" -> ")
                    if old != new:
                        edges[old].add(new)
    for name in ("ltm_iri_renames.tsv", "ltm_iri_alignment.tsv"):
        for row in table(CAT / name):
            edges[LTM + row["old_ltm_local"]].add(LTM + row["new_ltm_local"])

    history = load_history_module()
    first = history.read_entities(early)
    second = history.read_entities(later)
    retained = {key: key for key in first.keys() & second.keys()}
    retained.update(history.RENAMED)
    for old, new in retained.items():
        before, after = first[old].iri, second[new].iri
        if before != after:
            edges[before].add(after)
    edges["http://company.classification/signals"].add("http://company.classification/ltm")

    def final(iri, seen=frozenset()):
        if iri in seen:
            raise ValueError(f"Цикл в истории: {iri}")
        ends = {final(new, seen | {iri}) for new in edges.get(iri, ())}
        if len(ends) > 1:
            raise ValueError(f"Неоднозначная история: {iri}: {ends}")
        return next(iter(ends), iri)

    mapping = {iri: final(iri) for iri in edges}
    mapping = {old: new for old, new in mapping.items() if old != new}
    original = read_graph(early)
    source_iris = {str(term) for triple in original for term in triple if isinstance(term, URIRef)}
    source_mapping = {old: new for old, new in mapping.items() if old in source_iris}
    target_names = defaultdict(list)
    for subject, value in target.subject_objects(RDFS.label):
        target_names[str(subject)].append(str(value))
    write_table("iri.tsv", ["old_iri", "new_iri", "name"], [
        dict(old_iri=old, new_iri=new,
             name=" | ".join(sorted(target_names[new])) or "Удалённая сущность или IRI онтологии")
        for old, new in sorted(source_mapping.items())
    ])
    (HERE / "pairs_signals_original.txt").write_text(
        "".join(f"{old} -> {new}\n" for old, new in sorted(source_mapping.items())), encoding="utf-8")
    deletions = []
    for row in table(COMMENTS / "removed_entities.tsv"):
        aliases = {row["IRI в ранней модели"], row["IRI перед заменой comment"]} - {""}
        aliases.update(mapping.get(iri, iri) for iri in list(aliases))
        # Ранние удалённые классы могли быть в пространстве /ltm в рабочей копии.
        aliases.update(LTM + iri.split("#")[-1] for iri in list(aliases))
        for iri in sorted(aliases):
            deletions.append(dict(iri=iri, name=row["Старое наименование"],
                                  reason=row["Когда исчезла"]))
    write_table("deleted.tsv", ["iri", "name", "reason"], deletions)

    versions = [
        ("early-signals", early), ("original-ltm", later),
        ("iri-step1", RESULTS / "2026-11-26-ltm-iri-step1/Signals_iri_step1.owl"),
        ("iri-step2", RESULTS / "2026-11-26-ltm-iri-step2/Signals_iri_step2.owl"),
        ("iri-final", RESULTS / "2026-11-26-ltm-iri-final/Signals_final.owl"),
        ("comments", COMMENTS / "Signals_comments.owl"),
        ("current", CAT / "set-1/LTM.owl"),
    ]
    old_names = defaultdict(set)
    patches = []
    version_rows = []
    target_structure = structure(target)
    for key, path in versions:
        original = read_graph(path)
        graph = rename(original, mapping)
        for subject, predicate, value in graph:
            if predicate in {RDFS.comment, RDFS.label}:
                old_names[str(subject)].add(str(value))
        normalized = structure(graph)
        for action, triples in (("remove", set(normalized) - set(target_structure)),
                                ("add", set(target_structure) - set(normalized))):
            difference = Graph()
            for triple in triples:
                difference.add(triple)
            patches.extend(dict(version=key, action=action, triple=line)
                           for line in graph_lines(difference))
        version_rows.append(dict(version=key, source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                 source_triples=len(original), structure_sha256=fingerprint(normalized),
                                 target_sha256=fingerprint(target)))
    write_table("structure_patches.tsv", ["version", "action", "triple"], patches)
    write_table("versions.tsv", ["version", "source_sha256", "source_triples", "structure_sha256", "target_sha256"], version_rows)
    name_rows = []
    for subject, predicate, value in target:
        if predicate in {RDFS.label, RDFS.comment}:
            name_rows.append(dict(iri=str(subject), property=str(predicate), value=str(value),
                                  language=value.language or "", datatype=str(value.datatype or ""),
                                  old_names_json=json.dumps(sorted(old_names[str(subject)]), ensure_ascii=False)))
    name_rows.sort(key=lambda row: (row["iri"], row["property"], row["value"], row["language"]))
    write_table("names.tsv", ["iri", "property", "value", "language", "datatype", "old_names_json"], name_rows)
    print(f"Original Signals IRI pairs {len(source_mapping)}, names {len(name_rows)}, deleted aliases {len(deletions)}, patch rows {len(patches)}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("early", type=Path)
    parser.add_argument("later", type=Path)
    args = parser.parse_args()
    build(args.early, args.later)
