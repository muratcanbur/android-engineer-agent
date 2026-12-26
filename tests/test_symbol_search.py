"""Regression tests for Kotlin and Java symbol search & partial coverage labeling (#55)."""

from __future__ import annotations

from pathlib import Path

from aea.intelligence.search import code_outline, find_symbols


def test_kotlin_declaration_forms_and_extension_names(tmp_path: Path) -> None:
    kt = tmp_path / "app" / "src" / "main" / "kotlin" / "Extensions.kt"
    kt.parent.mkdir(parents=True)
    kt.write_text(
        """package com.example

value class UserId(val raw: String)

typealias ClickHandler = (UserId) -> Unit

inline fun <reified T : Any> parseJson(raw: String): T? = null

operator fun UserId.plus(other: UserId): UserId = this

fun <T> List<T>.secondOrNull(): T? = getOrNull(1)

fun String.toSlug(): String = lowercase()
""",
        encoding="utf-8",
    )

    syms = find_symbols(tmp_path)
    names = {s["symbol"] for s in syms}
    assert "UserId" in names
    assert "ClickHandler" in names
    assert "parseJson" in names
    assert "plus" in names
    assert "secondOrNull" in names
    assert "toSlug" in names
    # Receiver types must NOT be misattributed as the function name
    assert "String" not in names
    assert "List" not in names

    # Partial coverage must be explicitly labeled
    assert all(s.get("partial") is True for s in syms)

    outline = code_outline(tmp_path, "app/src/main/kotlin/Extensions.kt")
    assert outline["coverage"] == "partial"
    assert outline["coverage_limits"]
    outline_names = {d["symbol"] for d in outline["declarations"]}
    expected_outline = {"UserId", "ClickHandler", "parseJson", "plus", "secondOrNull", "toSlug"}
    assert expected_outline <= outline_names


def test_java_methods_and_classes_detected(tmp_path: Path) -> None:
    java = tmp_path / "app" / "src" / "main" / "java" / "Greeter.java"
    java.parent.mkdir(parents=True)
    java.write_text(
        """package com.example;

import java.util.List;

public class Greeter {
    @Override
    public String greet(String name) {
        return "Hello " + name;
    }

    public static <T> List<T> emptyItems() {
        return List.of();
    }

    private void resetState() {
    }
}
""",
        encoding="utf-8",
    )

    syms = find_symbols(tmp_path)
    names = {s["symbol"] for s in syms}
    assert "Greeter" in names
    assert "greet" in names
    assert "emptyItems" in names
    assert "resetState" in names

    outline = code_outline(tmp_path, "app/src/main/java/Greeter.java")
    assert outline["coverage"] == "partial"
    outline_names = {d["symbol"] for d in outline["declarations"]}
    assert {"Greeter", "greet", "emptyItems", "resetState"} <= outline_names
