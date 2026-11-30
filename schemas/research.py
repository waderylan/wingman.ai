"""Public research criteria and source-grounded option validation."""

import re
import copy
import json
import hashlib
import math
import unicodedata
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

def search_off_reply(organizer: str | None = None) -> str:
    """What every surface says when search is asked for while its switch is off."""
    if organizer:
        return f"Web search is off for this group. Only {organizer} can turn it on."
    return "Web search is off. Turn it on with the globe button, then ask again."


def research_schema():
    return json.loads(Path(__file__).with_name("research.schema.json").read_text(encoding="utf-8"))


def validate_research(record):
    Draft202012Validator(research_schema(), format_checker=FormatChecker()).validate(record)


def public_sources(sources):
    """Release only canonical public citation fields, with the same bounds as research records."""
    definition = research_schema()["properties"]["sources"]
    fields = definition["items"]["properties"]
    result = [{key: source[key] for key in fields if key in source} for source in sources]
    Draft202012Validator(definition, format_checker=FormatChecker()).validate(result)
    return result


def validate_result(result):
    schema = json.loads(Path(__file__).with_name("research-result.schema.json").read_text(encoding="utf-8"))
    registry = Registry().with_resource("research.schema.json", Resource.from_contents(research_schema()))
    Draft202012Validator(schema, registry=registry, format_checker=FormatChecker()).validate(result)
    return result


def mark_owner_prices(domain, request, text):
    from schemas.requests import supplied_price_quote
    if not request.get("web_search"):
        return
    prices = request.setdefault("research", {"sources": []}).setdefault("owner_prices", {})
    for field in domain["request_fields"]:
        if not field.get("prices"):
            continue
        choices = request["values"].get(field["name"], [])
        names = [c["value"] for c in choices]
        for choice in choices:
            if choice["price"] is not None and supplied_price_quote(text, choice["value"], choice["price"], names):
                prices[choice["value"].casefold()] = choice["price"]


def source_passages(source):
    kind = source.get("source_kind", "search_snippet")
    text = source.get("content", "")
    passages = []
    for body in (source.get("title", ""), text):
        start = 0
        while start < len(body):
            end = min(start + 900, len(body))
            if end < len(body):
                cut = max(body.rfind("\n", start + 300, end), body.rfind(" ", start + 300, end))
                if cut > start:
                    end = cut
            quote = body[start:end].strip()
            if quote:
                identity = hashlib.sha256((source["url"] + "|" + kind + "|" + quote).encode()).hexdigest()[:20]
                passages.append({"id": identity, "quote": quote, "source_kind": kind})
            start = end
    return passages


def normalized_name(value):
    text = unicodedata.normalize("NFKD", value).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c)).translate(str.maketrans("", "", "'’�"))
    return " " + " ".join(re.findall(r"\w+", text)) + " "


def quoted_usd_amounts(quote):
    number = r"(\d+(?:\.\d{1,2})?)(?![\d.]|,\d)"
    prefix = r"(?:\bUSD\s*|\bUS\$\s*)"
    result = []
    for match in re.finditer(prefix + number + r"(?:\s*[-–—]\s*(?:USD\s*|US\$\s*|\$\s*)?" + number + r")?", quote.replace(",", ""), re.I):
        result.append(float(match.group(2) or match.group(1)))
    result += [float(m.group(1)) for m in re.finditer(number + r"\s*(?:USD\b|U\.?S\.? dollars?\b)", quote.replace(",", ""), re.I)]
    return [amount for amount in result if math.isfinite(amount)]


def supports_price(quote, name, price):
    for span in re.split(r"(?<=[.!?])\s+|[\n;]", quote):
        if (normalized_name(name) in normalized_name(span)
                and set(quoted_usd_amounts(span)) == {price}
                and re.search(r"\bper (?:person|guest|adult)|/person|\bpp\b", span, re.I)
                and not re.search(r"\bper (?:night|room|item)|/night|\bnightly\b", span, re.I)):
            return True
    return False


def prepare_research(domain, request):
    request = copy.deepcopy(request)
    config = domain["research"]
    research = request.setdefault("research", {"sources": []})
    field = config["choices_field"]
    choices = request["values"].get(field, []) if field else []
    sourced = {s["candidate"].casefold() for s in research.get("sources", [])}
    supplied = set(research.get("supplied_options", []))
    owner_prices = research.setdefault("owner_prices", {})
    supplied.update(c["value"].casefold() for c in choices if c["value"].casefold() not in sourced)
    source_prices = {s["candidate"].casefold(): s["price"] for s in research.get("sources", [])}
    for choice in choices:
        name = choice["value"].casefold()
        if name not in sourced or choice["price"] != source_prices.get(name):
            owner_prices[name] = choice["price"]
    research["supplied_options"] = sorted(supplied)
    criteria = {f["name"]: request["values"].get(f["name"]) for f in domain["request_fields"] if not f.get("prices")}
    if research.get("criteria") and research["criteria"] != criteria:
        if field:
            request["values"][field] = [c for c in choices if c["value"].casefold() in supplied]
            for choice in request["values"][field]:
                choice["price"] = owner_prices.get(choice["value"].casefold())
        research["sources"] = []
    research["criteria"] = criteria
    return request


def research_criteria(domain, request):
    """The public projection used for both query generation and research identity."""
    config = domain.get("research")
    values = request["values"]
    if not config or not str(values.get(config["context_field"], "")).strip():
        return None
    names = {config["context_field"], config["preferences_field"], config["budget_field"], config.get("location_field")}
    names.update(f["name"] for f in domain["request_fields"] if f.get("role"))
    criteria = {name: values[name] for name in sorted(names - {None}) if values.get(name) is not None}
    choices = values.get(config["choices_field"], []) if config["choices_field"] else []
    # Options this search added are results, not criteria, so saving them does not start another search.
    research = request.get("research", {})
    supplied = set(research.get("supplied_options", []))
    discovered = {source["candidate"].casefold() for source in research.get("sources", [])} - supplied
    choices = [choice for choice in choices if choice["value"].casefold() not in discovered]
    criteria["named_options"] = [c["value"] for c in choices]
    return criteria


def grounded_options(output, evidence):
    sources = {s["url"]: s for s in evidence}
    choices, citations = [], []
    for option in output.get("options", [])[:3]:
        source = sources.get(option.get("url"))
        name, passage = str(option.get("name") or "").strip(), str(option.get("quote") or "").strip()
        if not source or not name or len(name) > 80 or not passage:
            raise ValueError("Each option needs a short name, a returned source URL and a supporting passage")
        text = source["title"] + "\n" + source["content"]
        if passage not in text:
            raise ValueError("Copy an exact passage retrieved from the selected source")
        price, quote = option.get("price"), str(option.get("price_quote") or "").strip()
        if quote and quote not in text:
            raise ValueError("Copy the price passage exactly from its source")
        if price is not None:
            if (isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price < 0
                    or not quote or quote not in text
                    or quote not in source.get("page_content", "")
                    or re.search(r"\bper (?:night|room|item)|/night|\bnightly\b", quote, re.I)
                    or not supports_price(quote, name, price)):
                raise ValueError("A price needs an exact USD source amount naming the place and a per-person estimate; item prices and unclear currencies remain unknown")
        if name.casefold() in {c["value"].casefold() for c in choices}:
            continue
        choices.append({"value": name, "price": price})
        citations.append({"candidate": name, "url": source["url"], "title": source["title"], "quote": passage,
                          "price": price, "price_quote": quote,
                          "source_kind": "page" if passage in source.get("page_content", "") else "search_snippet",
                          "retrieved_at": source["retrieved_at"]})
    return choices, citations


def merge_options(current, discovered, research):
    """New options are added only when the owner named none; supplied prices are never replaced."""
    allow_new = not research.get("supplied_options")
    owner_prices = research.get("owner_prices", {})
    result = [dict(c) for c in current]
    by_name = {c["value"].casefold(): c for c in result}
    for choice in discovered:
        old = by_name.get(choice["value"].casefold())
        if old:
            if owner_prices.get(old["value"].casefold()) is None:
                old["price"] = choice["price"]
        elif allow_new:
            result.append(choice)
            by_name[choice["value"].casefold()] = choice
    return result[:20]
