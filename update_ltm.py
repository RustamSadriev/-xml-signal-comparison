"""Обновить самостоятельную ЛТМ по текстовым таблицам рядом со скриптом."""
import argparse
import ast
import csv
import hashlib
import re
from collections import defaultdict
from io import StringIO
from pathlib import Path

from rdflib import BNode, Graph, Literal, RDF, RDFS, URIRef, OWL
from rdflib.compare import to_canonical_graph
from rdflib.plugins.serializers.nt import _nt_row


HERE = Path(__file__).resolve().parent
NAME_PROPERTIES = {RDFS.label, RDFS.comment}
SCRIPT_VERSION = "2026-11-30.4"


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


def migrate(input_path, output_path, data_dir):
    if input_path.resolve() == output_path.resolve():
        raise ValueError("Для результата нужен отдельный путь.")
    if output_path.exists():
        raise ValueError(f"Файл результата уже существует: {output_path}")
    mapping = {}
    for row in rows(data_dir / "iri.tsv"):
        old, new = row["old_iri"], row["new_iri"]
        if old in mapping or old == new:
            raise ValueError(f"Повтор или тождественная замена в iri.tsv: {old}")
        mapping[old] = new
    if set(mapping) & set(mapping.values()):
        raise ValueError("iri.tsv должен содержать сразу конечные IRI.")

    source = read_graph(input_path)
    if list(source.triples((None, OWL.imports, None))):
        raise ValueError("Обнаружены импорты. Этот комплект рассчитан на самостоятельную ЛТМ.")

    renamed = rename(source, mapping)
    current = structure(renamed)
    digest = fingerprint(current)
    versions = [row for row in rows(data_dir / "versions.tsv") if row["structure_sha256"] == digest]
    if not versions:
        ontologies = sorted(repr(str(iri)) for iri in source.subjects(RDF.type, OWL.Ontology))
        raise ValueError("Структура отличается от сохранённых версий. Результат не записан.\n"
                         f"Файл модели: {input_path.resolve()}\n"
                         f"Папка таблиц: {data_dir.resolve()}\n"
                         f"IRI онтологий: {', '.join(ontologies) or 'не объявлены'}\n"
                         f"SHA-256 структуры: {digest}. Нужна сверка этой рабочей копии.")
    version = versions[0]
    patches = [row for row in rows(data_dir / "structure_patches.tsv")
               if row["version"] == version["version"]]
    for action in ("remove", "add"):
        triples = [row["triple"] for row in patches if row["action"] == action]
        text = "\n".join(triples)
        context = {label: BNode(label) for label in re.findall(r"_:([A-Za-z0-9_]+)", text)}
        changes = Graph().parse(data=text, format="nt", bnode_context=context) if triples else Graph()
        for triple in changes:
            if action == "remove":
                if triple not in current:
                    raise ValueError("Патч не соответствует структуре входной модели.")
                current.remove(triple)
            else:
                current.add(triple)

    for row in rows(data_dir / "names.tsv"):
        datatype = URIRef(row["datatype"]) if row["datatype"] else None
        value = Literal(row["value"], lang=row["language"] or None,
                        datatype=datatype, normalize=False)
        current.add((URIRef(row["iri"]), URIRef(row["property"]), value))
    deleted = {URIRef(row["iri"]) for row in rows(data_dir / "deleted.tsv")}
    if any(term in deleted for triple in current for term in triple):
        raise ValueError("В результате сохранилась ссылка на удалённую сущность.")
    if fingerprint(current) != version["target_sha256"]:
        raise ValueError("Итог не совпадает с проверенной актуальной ЛТМ.")

    current.bind("ltm", "http://company.classification/ltm#")
    current.bind("owl", OWL)
    current.bind("rdfs", RDFS)
    raw = current.serialize(format="xml", encoding="utf-8")
    roundtrip = Graph().parse(data=raw, format="xml")
    if fingerprint(roundtrip) != version["target_sha256"]:
        raise ValueError("Ошибка проверки сериализованного RDF/XML.")
    # Режим xb защищает существующий файл даже при одновременном запуске.
    with output_path.open("xb") as stream:
        stream.write(raw)
    print(f"Версия структуры: {version['version']}")
    print(f"Результат: {output_path.resolve()}")
    print(f"RDF-троек: {len(current)}. Полное совпадение с актуальной самостоятельной ЛТМ подтверждено.")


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
