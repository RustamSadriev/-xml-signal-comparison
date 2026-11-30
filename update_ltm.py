"""Обновить самостоятельную ЛТМ по текстовым таблицам рядом со скриптом."""
import argparse
import ast
import csv
import hashlib
import re
from collections import defaultdict
from io import StringIO
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from rdflib import BNode, Graph, Literal, RDF, RDFS, URIRef, OWL
from rdflib.compare import to_canonical_graph
from rdflib.plugins.serializers.nt import _nt_row


HERE = Path(__file__).resolve().parent
NAME_PROPERTIES = {RDFS.label, RDFS.comment}
SCRIPT_VERSION = "2026-11-30.6"


def table_text(path):
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1251")
        except UnicodeDecodeError as error:
            raise ValueError(f"Не удалось прочитать {path.name}. Сохраните файл в UTF-8.") from error


def rows(path):
    tuple_path = path.with_suffix(".txt")
    if tuple_path.exists():
        try:
            table = ast.literal_eval(table_text(tuple_path))
        except (ValueError, SyntaxError) as error:
            raise ValueError(f"Ошибка записи кортежей в {tuple_path.name}: {error}") from error
        if not isinstance(table, (list, tuple)) or not table:
            raise ValueError(f"В {tuple_path.name} нужен список кортежей с заголовком.")
        fields = table[0]
        if (not isinstance(fields, tuple) or not all(isinstance(field, str) for field in fields)
                or not fields or len(fields) != len(set(fields))):
            raise ValueError(f"Первый кортеж {tuple_path.name} должен содержать названия полей.")
        result = []
        for index, values in enumerate(table[1:], start=2):
            if (not isinstance(values, tuple) or len(values) != len(fields)
                    or not all(isinstance(value, str) for value in values)):
                raise ValueError(f"Ошибка в кортеже {index} файла {tuple_path.name}.")
            result.append(dict(zip(fields, values)))
        return result
    return list(csv.DictReader(StringIO(table_text(path), newline=""), delimiter="\t"))


def canonical(graph):
    """Канонизировать отдельные связанные компоненты анонимных узлов.

    В компоненту входят также тройки, связывающие её с именованными узлами.
    Это сохраняет ограничения, RDF-списки и SWRL без зависимости от nodeID.
    """
    parents = {}

    def root(node):
        parents.setdefault(node, node)
        while parents[node] != node:
            parents[node] = parents[parents[node]]
            node = parents[node]
        return node

    for subject, predicate, obj in graph:
        if isinstance(subject, BNode) and isinstance(obj, BNode):
            parents[root(subject)] = root(obj)
    result = Graph()
    chunks = defaultdict(Graph)
    for triple in graph:
        blank = next((term for term in triple if isinstance(term, BNode)), None)
        if blank is None:
            result.add(triple)
        else:
            chunks[root(blank)].add(triple)
    copies = defaultdict(int)
    for chunk in chunks.values():
        normalized = to_canonical_graph(chunk)
        lines = graph_lines(normalized)
        digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
        occurrence = copies[digest]
        copies[digest] += 1
        for triple in normalized:
            result.add(tuple(BNode(f"b{digest}_{occurrence}_{term}")
                             if isinstance(term, BNode) else term for term in triple))
    return result


def graph_lines(graph):
    return sorted(_nt_row(triple).rstrip("\n") for triple in graph)


def fingerprint(graph):
    return hashlib.sha256(("\n".join(graph_lines(canonical(graph))) + "\n").encode("utf-8")).hexdigest()


def rename(graph, mapping):
    def replace(term):
        if isinstance(term, URIRef):
            return URIRef(mapping.get(str(term), str(term)))
        if isinstance(term, Literal) and term.datatype:
            return Literal(str(term), datatype=replace(term.datatype), normalize=False)
        return term

    result = Graph()
    for triple in graph:
        result.add(tuple(replace(term) for term in triple))
    return result


def normalize_legacy_namespaces(graph):
    """Привести исторические пространства имён Signals к адресам таблиц."""
    terms = {term for triple in graph for term in triple if isinstance(term, URIRef)}
    terms.update(term.datatype for triple in graph for term in triple
                 if isinstance(term, Literal) and term.datatype)
    aliases = {}
    for term in terms:
        parts = urlsplit(str(term))
        if (parts.scheme not in {"http", "https"}
                or parts.netloc.lower() not in {"company.classification", "transneft.classification"}
                or parts.path.rstrip("/") not in {"/signals", "/ltm", "/asutp"}
                or parts.query):
            continue
        normalized = urlunsplit(("http", "company.classification", parts.path.rstrip("/"), "", parts.fragment))
        if str(term) != normalized:
            aliases[str(term)] = normalized
    return rename(graph, aliases), len(aliases)


def structure(graph):
    result = Graph()
    for triple in graph:
        if triple[1] not in NAME_PROPERTIES:
            result.add(triple)
    return canonical(result)


def read_graph(path):
    # Литералы должны сохраняться, включая исходную лексическую форму чисел.
    import rdflib
    rdflib.NORMALIZE_LITERALS = False
    return Graph().parse(path, format="xml")


def optional_rows(data_dir, name):
    path = data_dir / f"{name}.tsv"
    if path.exists() or path.with_suffix(".txt").exists():
        return rows(path)
    return []


def apply_historical_patch(graph, patch_rows):
    """Применить историческую правку, если её исходные тройки есть в модели.

    Дополнительные сущности и аннотации не мешают такой локальной правке.
    Если подходящего патча нет, замены IRI, подписей и удаления выполняются
    самостоятельно в основном алгоритме.
    """
    versions = defaultdict(list)
    for row in patch_rows:
        versions[row["version"]].append(row)
    best = None
    for version, changes in versions.items():
        parsed = {}
        for action in ("remove", "add"):
            text = "\n".join(row["triple"] for row in changes if row["action"] == action)
            context = {label: BNode(label) for label in re.findall(r"_:([A-Za-z0-9_]+)", text)}
            parsed[action] = Graph().parse(data=text, format="nt", bnode_context=context) if text else Graph()
        removed = parsed["remove"]
        if removed and all(triple in graph for triple in removed):
            if best is None or len(removed) > len(best[1]["remove"]):
                best = version, parsed
    if best is None:
        return "0"
    version, parsed = best
    for triple in parsed["remove"]:
        graph.remove(triple)
    for triple in parsed["add"]:
        graph.add(triple)
    # История включает перенос шести свойств аннотаций из /signals в /ltm.
    # Переносим и дополнительные аннотации этих свойств, включая их подписи.
    introduced = defaultdict(list)
    for subject in parsed["add"].subjects(RDF.type, OWL.AnnotationProperty):
        introduced[str(subject).rsplit("#", 1)[-1]].append(subject)
    annotation_moves = {}
    for subject in parsed["remove"].subjects(RDF.type, OWL.AnnotationProperty):
        targets = introduced.get(str(subject).rsplit("#", 1)[-1], ())
        if len(targets) == 1:
            annotation_moves[str(subject)] = str(targets[0])
    if annotation_moves:
        translated = rename(graph, annotation_moves)
        graph.remove((None, None, None))
        for triple in translated:
            graph.add(triple)
    return version


def remove_entities(graph, deleted):
    """Удалить сущности и затрагивающие их анонимные аксиомы целиком."""
    by_term = defaultdict(set)
    for triple in graph:
        for term in triple:
            by_term[term].add(triple)
            if isinstance(term, Literal) and term.datatype:
                by_term[term.datatype].add(triple)
    # Именованные правила и групповые аксиомы также удаляются целиком,
    # когда их тело, заголовок или список ссылается на удалённую сущность.
    axiom_types = {URIRef("http://www.w3.org/2003/11/swrl#Imp"), OWL.Axiom,
                   OWL.AllDisjointClasses, OWL.AllDisjointProperties, OWL.AllDifferent,
                   OWL.NegativePropertyAssertion, RDF.Statement}
    axiom_nodes = {subject for kind in axiom_types for subject in graph.subjects(RDF.type, kind)}
    doomed = set(deleted)
    pending = list(deleted)
    while pending:
        node = pending.pop()
        for triple in by_term.get(node, ()):
            for term in triple:
                if (isinstance(term, BNode) or term in axiom_nodes) and term not in doomed:
                    doomed.add(term)
                    pending.append(term)
    removed = set()
    for node in doomed:
        removed.update(by_term.get(node, ()))
    for triple in removed:
        graph.remove(triple)


def migrate(input_path, output_path, data_dir):
    if input_path.resolve() == output_path.resolve():
        raise ValueError("Для результата нужен отдельный путь.")
    if output_path.exists():
        raise ValueError(f"Файл результата уже существует: {output_path}")
    mapping = {}
    for row in rows(data_dir / "iri.tsv"):
        old, new = row["old_iri"], row["new_iri"]
        if old in mapping or old == new:
            raise ValueError(f"Повтор или тождественная замена в iri.txt: {old}")
        mapping[old] = new
    if set(mapping) & set(mapping.values()):
        raise ValueError("iri.txt должен содержать сразу конечные IRI.")

    source = read_graph(input_path)
    if list(source.triples((None, OWL.imports, None))):
        raise ValueError("Обнаружены импорты. Этот комплект рассчитан на самостоятельную ЛТМ.")
    source, namespace_changes = normalize_legacy_namespaces(source)
    used_iris = {str(term) for triple in source for term in triple if isinstance(term, URIRef)}
    changed_iris = len(used_iris.intersection(mapping))
    current = canonical(rename(source, mapping))

    deleted = set()
    for row in rows(data_dir / "deleted.tsv"):
        deleted.add(URIRef(row["iri"]))
        deleted.add(URIRef(mapping.get(row["iri"], row["iri"])))
    removed_entities = len(deleted & {term for triple in current for term in triple})
    # Исторические патчи дополняют простые замены, когда подходят локально.
    # Контрольная сумма всей рабочей модели не является условием запуска.
    patch = apply_historical_patch(current, optional_rows(data_dir, "structure_patches"))
    remove_entities(current, deleted)

    names = defaultdict(set)
    for row in rows(data_dir / "names.tsv"):
        datatype = URIRef(row["datatype"]) if row["datatype"] else None
        value = Literal(row["value"], lang=row["language"] or None,
                        datatype=datatype, normalize=False)
        names[URIRef(row["iri"])].add((URIRef(row["property"]), value))
    present = {term for triple in current for term in triple if isinstance(term, URIRef)}
    matched_names = names.keys() & present
    for subject in matched_names:
        current.remove((subject, RDFS.comment, None))
        current.remove((subject, RDFS.label, None))
        for predicate, value in names[subject]:
            current.add((subject, predicate, value))
    # Для сущностей вне реестра переносим имеющиеся comment в label
    # с сохранением текста, языка и типа литерала.
    for subject, _, value in list(current.triples((None, RDFS.comment, None))):
        current.remove((subject, RDFS.comment, value))
        current.add((subject, RDFS.label, value))

    remaining_iris = {str(term) for triple in current for term in triple if isinstance(term, URIRef)}
    if remaining_iris.intersection(mapping):
        raise ValueError("В результате сохранились прежние IRI из таблицы замен.")
    if any(term in deleted for triple in current for term in triple):
        raise ValueError("В результате сохранилась ссылка на удалённую сущность.")
    for subject in matched_names:
        actual = {(predicate, value) for _, predicate, value in current.triples((subject, None, None))
                  if predicate in NAME_PROPERTIES}
        if actual != names[subject]:
            raise ValueError(f"Ошибка обновления наименований у {subject}.")

    current.bind("ltm", "http://company.classification/ltm#")
    current.bind("owl", OWL)
    current.bind("rdfs", RDFS)
    digest = fingerprint(current)
    raw = current.serialize(format="xml", encoding="utf-8")
    roundtrip = Graph().parse(data=raw, format="xml")
    if fingerprint(roundtrip) != digest:
        raise ValueError("Ошибка проверки сериализованного RDF/XML.")
    # Режим xb защищает существующий файл даже при одновременном запуске.
    with output_path.open("xb") as stream:
        stream.write(raw)
    known_types = {OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty}
    unknown = sorted({str(subject) for kind in known_types for subject in current.subjects(RDF.type, kind)
                      if isinstance(subject, URIRef) and subject not in names})
    print(f"Результат: {output_path.resolve()}")
    print(f"Приведено старых IRI пространств имён: {namespace_changes}.")
    print(f"Заменено IRI: {changed_iris}. Обновлено наименований сущностей: {len(matched_names)}.")
    print(f"Удалено IRI из таблицы удалений: {removed_entities}.")
    print(f"Исторические правки: {patch}.")
    print(f"Сущностей вне таблицы наименований: {len(unknown)}.")
    for iri in unknown:
        print(f"  {iri}")
    print(f"Обновление завершено. RDF-троек: {len(current)}.")
    if any(row["target_sha256"] == digest for row in optional_rows(data_dir, "versions")):
        print("Результат совпадает с сохранённой актуальной самостоятельной ЛТМ.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Старая самостоятельная модель в RDF/XML")
    parser.add_argument("output", type=Path, help="Новый файл RDF/XML для Protégé")
    parser.add_argument("--data", type=Path, default=HERE, help="Папка текстовых таблиц")
    parser.add_argument("--version", action="version", version=SCRIPT_VERSION)
    args = parser.parse_args()
    try:
        migrate(args.input, args.output, args.data)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Ошибка (скрипт {SCRIPT_VERSION}): {error}\n")


if __name__ == "__main__":
    main()
