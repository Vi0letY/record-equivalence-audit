"""Project verified, source-bound slide claims from a frozen paper evidence ledger.

This is a deterministic guard, not a paper reader or a PPTX renderer.
Python 3.10+ (stdlib), with local Poppler pdftotext for real PDF text layers.
"""
import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata

ROLES = {"question", "method", "result", "limitations"}
LIMITS = {
    "purpose": "Freeze evidence cards independently from the draft before checking",
    "scope": "Exact lexical location; approval labels are annotations, not inferred semantics",
    "unsupported": "OCR, evidence inference, image extraction, statistical inference and deck rendering",
}
INFERENCE = {"generalization": "not_established", "significance": "not_reported"}
TITLES = {"question": "Study question", "method": "Methods",
          "result": "Observed comparison", "limitations": "Study limits"}
CUES = {
    "question": "Introduce the comparison as a question, not as a result.",
    "method": "Specify the unit of analysis before presenting the counts.",
    "result": "Explain percentage points as a difference between rates. Keep the tested condition explicit.",
    "limitations": "Distinguish an untested setting from a finding. Treat external validation as future work.",
}
NUM = re.compile(r"[+-]?(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,6})?")


class Review(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def need(condition, code, detail):
    if not condition:
        raise Review(code, detail)


def exact(obj, fields, loc):
    need(isinstance(obj, dict) and obj.keys() == set(fields.split()),
         "contract_shape", f"{loc}: expected fields {fields}")
    return obj


def norm(s):
    # A compatibility fold silently turns 10³ into 103 and m² into m2.
    # Keep the same scientific spelling for source lookup and displayed text.
    return " ".join(unicodedata.normalize("NFC", s).split())


def string(s, loc, size=400):
    need(isinstance(s, str) and 0 < len(norm(s)) <= size, "contract_shape", f"{loc}: invalid text")
    return norm(s)


def no_duplicates(pairs):
    obj = {}
    for k, v in pairs:
        need(k not in obj, "contract_shape", f"duplicate JSON key {k}")
        obj[k] = v
    return obj


def invalid_constant(name):
    raise Review("contract_shape", f"non-finite JSON literal {name}")


def parse(raw):
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=no_duplicates,
                          parse_constant=invalid_constant)
    except (UnicodeError, json.JSONDecodeError) as e:
        raise Review("contract_shape", str(e)) from e


def read(path, limit):
    with path.open("rb") as inp:
        data = inp.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds supported size")
    return data


def digest(raw):
    return sha256(raw).hexdigest()


def extract(pdf):
    local = shutil.which("pdftotext")
    need(local, "pdf_text_tool_unavailable", "Local Poppler pdftotext was not found")
    try:
        p = subprocess.run([local, "-layout", "-enc", "UTF-8", "-", "-"], input=pdf,
                           capture_output=True, timeout=45)
        text = p.stdout.decode("utf-8")
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as e:
        raise Review("pdf_text_unavailable", str(e)) from e
    need(p.returncode == 0 and len(p.stdout) <= 12 << 20, "pdf_text_unavailable",
         f"Poppler text extraction failed or exceeds supported size (exit {p.returncode})")
    # Physical page boundaries. Keep internal blank pages and never match across pages.
    pages = text.split("\f")
    if not pages[-1].strip():
        pages.pop()
    pages = [page.splitlines() for page in pages]
    need(any(any(norm(line) for line in page) for page in pages), "pdf_text_unavailable",
         "No usable text layer; do not guess from a scanned or empty page")
    return pages


def locate(pages, loc, srcsha, cid):
    exact(loc, "page anchor excerpt", f"{cid}.locator")
    n = loc["page"]
    anchor, excerpt = string(loc["anchor"], cid), string(loc["excerpt"], cid, 1800)
    need(type(n) is int and 1 <= n <= len(pages), "locator_page_missing", f"{cid}: PDF page {n!r}")
    need(excerpt.startswith(anchor), "locator_anchor_mismatch", f"{cid}: excerpt must start with its anchor")
    pos, spans, words = 0, [], []
    for i, raw in enumerate(pages[n - 1], 1):
        if clean := norm(raw):
            spans.append((i, pos, pos + len(clean)))
            words.append(clean)
            pos += len(clean) + 1
    text = " ".join(words)
    found = list(re.finditer(re.escape(excerpt), text))
    need(found, "locator_excerpt_missing", f"{cid}: exact excerpt not found on physical PDF page {n}")
    need(len(found) == 1, "locator_excerpt_ambiguous", f"{cid}: excerpt repeats on PDF page {n}")
    a, b = found[0].span()
    covered = [i for (i, x, y) in spans if x < b and y > a]
    return {"id": cid, "pdf_page": n, "anchor": anchor, "excerpt": excerpt,
            "excerpt_sha256": digest(excerpt.encode("utf-8")), "extracted_lines": [min(covered), max(covered)],
            "pdf_sha256": srcsha}


def counts(raw, where):
    exact(raw, "label count total", where)
    label = string(raw["label"], where, 80)
    n, d = raw["count"], raw["total"]
    need(type(n) is int and type(d) is int and 0 <= n <= d <= 10**8 and d > 0,
         "count_fraction_invalid", f"{where}: nonnegative integer count over positive denominator required")
    return label, n, d


def supported_card(card, pages, srcsha, other_result_anchors):
    need(isinstance(card, dict), "contract_shape", "invalid card")
    cid = string(card.get("id"), "card.id", 64)
    role = card.get("role")
    need(isinstance(role, str) and role in ROLES, "contract_shape", f"{cid}: invalid role")
    exact(card, "id role locator comparison limitations_card" if role == "result" else "id role locator text", cid)
    proof = locate(pages, card["locator"], srcsha, cid)
    quote = proof["excerpt"]
    if role != "result":
        lines = card["text"]
        need(isinstance(lines, list) and 1 <= len(lines) <= 5, "contract_shape", f"{cid}: expected approved text lines")
        for line in lines:
            need(string(line, cid) in quote, "unbound_text", f"{cid}: a displayed line has no literal support")
        return proof
    fact = exact(card["comparison"], "figure evidence_kind classification_quote owner scope metric baseline refined", cid)
    figure = string(fact["figure"], cid, 80)
    declared = string(fact["classification_quote"], cid)
    need(declared == proof["anchor"] and re.match(re.escape(figure) + r"(?=[\s.:;,(-]|$)", declared),
         "figure_caption_mismatch", f"{cid}: figure ID and classification must be anchored to the caption")
    need(not any(marker != declared and marker in quote for marker in other_result_anchors),
         "source_cross_panel", f"{cid}: a result excerpt crosses two registered panel anchors")
    need(fact["evidence_kind"] in ("observed", "simulation", "schematic", "prior"),
         "contract_shape", f"{cid}: unsupported evidence kind")
    string(fact["owner"], cid)
    scope = exact(fact["scope"], "object condition", cid)
    for atom in [scope["object"], scope["condition"], fact["metric"]]:
        need(string(atom, cid) in quote, "source_condition_unbound", f"{cid}: metric, object or condition not in excerpt")
    for key in ("baseline", "refined"):
        label, n, d = counts(fact[key], f"{cid}.{key}")
        pattern = r"(?<!\w)" + re.escape(label) + rf"\s*[:=]?\s*{n}\s*/\s*{d}(?![0-9./])"
        # A period is legal at the end of the literal fraction, not if a trailing digit follows it.
        pattern = pattern.replace(r"(?![0-9./])", r"(?![0-9/]|\.[0-9])")
        need(re.search(pattern, quote), "source_fraction_unbound",
             f"{cid}: {key} label and its count/denominator must be adjacent in the excerpt")
    string(card["limitations_card"], f"{cid}.limitations_card")
    need(norm(fact["baseline"]["label"]) != norm(fact["refined"]["label"]),
         "comparison_ambiguous", f"{cid}: baseline and refined names are not distinct")
    return proof


def one_decimal(value):
    # Round an exact rational to one decimal place, with halves away from zero.
    absolute = abs(value) * 10
    q, r = divmod(absolute.numerator, absolute.denominator)
    q += int(2 * r >= absolute.denominator)
    return ("-" if value < 0 and q else "") + f"{q // 10}.{q % 10}"


def result_claim(card, claim):
    cid, f = card["id"], card["comparison"]
    need(f["evidence_kind"] == "observed" and f["owner"] == "this_study",
         "not_observed_evidence", f"{cid}: result requires an observed finding of this study")
    exact(claim, "figure evidence_kind owner scope metric baseline refined effect inference", f"{cid}.claim")
    if claim["figure"] != f["figure"]:
        raise Review("figure_mismatch", f"{cid}: result points to a different figure or panel")
    for attr in ("evidence_kind", "owner", "scope", "metric"):
        need(claim[attr] == f[attr], "claim_context_mismatch", f"{cid}: {attr} does not match the source card")
    before, after = [counts(f[k], cid) for k in ("baseline", "refined")]
    for key, row in (("baseline", before), ("refined", after)):
        got = claim[key]
        need(isinstance(got, list) and len(got) == 2 and all(type(x) is int for x in got)
             and got == list(row[1:]), "claim_values_mismatch", f"{cid}: {key} count or denominator changed")
    need(claim["inference"] == INFERENCE, "unsupported_inference",
         f"{cid}: descriptive evidence cannot supply a significance or cross-device claim")
    u, v = (Fraction(n, d) for _, n, d in (before, after))
    delta = (v - u) * 100
    expected_pp = one_decimal(delta)
    effect = exact(claim["effect"], "unit value", f"{cid}.effect")
    value = effect["value"]
    need(isinstance(value, str) and NUM.fullmatch(value), "contract_shape", f"{cid}: effect must be a decimal string")
    if effect["unit"] != "percentage_points" or Fraction(value) != Fraction(expected_pp):
        extra = (f"; true relative change = {one_decimal(delta / u)}%"
                 if effect["unit"] == "relative_percent" and u else
                 "; relative change is undefined at zero baseline" if effect["unit"] == "relative_percent" else "")
        raise Review("effect_mismatch", f"{cid}: required change = {expected_pp} percentage points{extra}")
    a, b = one_decimal(u * 100), one_decimal(v * 100)
    scope = f["scope"]
    msg = (f"{before[0]}: {before[1]}/{before[2]} ({a}%); "
           f"{after[0]}: {after[1]}/{after[2]} ({b}%).")
    signed_pp = "+" + expected_pp if delta > 0 and expected_pp != "0.0" else expected_pp
    return ([f"{f['metric']}: {msg}", f"Change: {signed_pp} percentage points.",
             f"{scope['object']}; {scope['condition']}."],
            {"figure": f["figure"], "evidence_kind": f["evidence_kind"], "owner": f["owner"],
             "scope": scope, "metric": f["metric"], "baseline": list(before[1:]), "refined": list(after[1:]),
             "baseline_percent": a, "refined_percent": b,
             "effect": {"unit": "percentage_points", "value": expected_pp},
             "inference": INFERENCE.copy(), "limitations_card": card["limitations_card"]})


def verify(pdf, card_raw, plan_raw):
    result = {"source_sha256": digest(pdf), "cards_sha256": digest(card_raw), "plan_sha256": digest(plan_raw),
              "method_limits": LIMITS, "slides": [], "issues": [], "status": "needs_review"}
    try:
        ledger = exact(parse(card_raw), "case_id source_sha256 roles cards", "ledger")
        plan = exact(parse(plan_raw), "case_id cards_sha256 slides", "plan")
        result["case_id"] = string(ledger["case_id"], "case_id", 100)
        need(plan["case_id"] == ledger["case_id"] and plan["cards_sha256"] == result["cards_sha256"] and
             ledger["source_sha256"] == result["source_sha256"], "binding_mismatch",
             "PDF, ledger and plan binding hashes/case ID do not agree")
        roles, input_cards, proposed = ledger["roles"], ledger["cards"], plan["slides"]
        need(isinstance(roles, list) and 4 <= len(roles) <= 50 and
             all(isinstance(x, str) and x in ROLES for x in roles) and set(roles) == ROLES,
             "contract_shape", "roles must cover question, method, result and limitations")
        need(isinstance(input_cards, list) and 4 <= len(input_cards) <= 100 and isinstance(proposed, list),
             "contract_shape", "expected card and slide lists")
        need(all(isinstance(row, dict) for row in proposed) and
             [row.get("role") for row in proposed] == roles, "slide_roles_mismatch",
             "page count, sequence or coverage differs from the frozen roles")
        pages = extract(pdf)
        cards, proofs = {}, {}
        result_anchors = [norm(c["locator"]["anchor"]) for c in input_cards
                          if isinstance(c, dict) and c.get("role") == "result"
                          and isinstance(c.get("locator"), dict) and isinstance(c["locator"].get("anchor"), str)]
        for card in input_cards:
            proof = supported_card(card, pages, result["source_sha256"], result_anchors)
            cid = proof["id"]
            need(cid == card["id"] and cid not in cards, "contract_shape", f"duplicate or unnormalized card ID {cid}")
            proofs[cid], cards[cid] = proof, card
        selected = [string(row.get("card"), "slide.card", 64) for row in proposed]
        slides = []
        for i, row in enumerate(proposed, 1):
            role, cid = row["role"], selected[i - 1]
            exact(row, "role card claim" if role == "result" else "role card", f"slide {i}")
            card = cards.get(cid)
            need(card and card["role"] == role, "slide_card_mismatch", f"slide {i}: {cid} not found or has a different role")
            proof = proofs[cid]
            figure, datum, sources, note = None, None, [proof], CUES[role]
            if role == "result":
                lines, datum = result_claim(card, row["claim"])
                limit = datum["limitations_card"]
                need(limit in selected and limit in cards and cards[limit]["role"] == "limitations",
                     "missing_limitations", f"slide {i}: include the linked source limitation")
                sources.append(proofs[limit])
                figure = {"panel": datum["figure"], "pdf_page": proof["pdf_page"], "caption_anchor": proof["anchor"],
                          "asset_key": cid, "status": "source_caption_checked_asset_requires_separate_binding"}
            else:
                lines = [norm(line) for line in card["text"]]
            references = "; ".join(f"PDF p. {s['pdf_page']} ({s['anchor']})" for s in sources)
            slides.append({"page": i, "role": role, "title": TITLES[role], "speaker_notes": note + "\nSources: " + references,
                           "evidence": sources, "figure": figure, "result": datum,
                           "claims": [{"text": line, "evidence_ids": [cid]} for line in lines]})
        result.update({"slides": slides, "status": "checks_passed"})
    except Review as issue:
        result["issues"].append({"code": issue.code, "detail": str(issue)})
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pdf", type=Path, required=True)
    p.add_argument("--cards", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True, help="fresh JSON path")
    args = p.parse_args()
    try:
        r = verify(read(args.pdf, 64 << 20), read(args.cards, 1 << 20), read(args.plan, 1 << 20))
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(r, out, indent=2, ensure_ascii=False, allow_nan=False, sort_keys=True)
            out.write("\n")
        print(f"{r['status']}: {len(r['slides'])} released pages, {len(r['issues'])} issue(s)")
        return 0 if r["status"] == "checks_passed" else 2
    except (OSError, ArithmeticError, ValueError, TypeError) as e:
        print(f"paper_claims: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

