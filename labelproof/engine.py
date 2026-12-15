"""LabelProof answer engine: the graph decides what the LLM may read, and code decides refusals.

ask(question) ->
  1. drug      : SelfGraph search over Drug entities (names + brand/generic aliases)
  2. version   : the drug's current HAS_LABEL relation (or as_of a date): never a stale label
  3. sections  : SelfGraph check_answerable maps question words to section types via the
                 schema ontology (e.g. "pregnant" -> SpecificPopulations)
  4. silent?   : content terms that are neither in the graph nor anywhere in that label
                 version's text, weighted by rarity across all labels -> refuse with no LLM call
  5. context   : retrieve(entity_ids=routed sections, depth=0, numbered) + best passages of
                 the same version (BM25 via SelfGraph search), never another version's text
  6. answer    : the LLM answers only from numbered context, citing [n]; check_citations
                 flags any sentence the context doesn't support
Every step is returned in `trace` so the site can show why.
"""
import json, math, re, time
from collections import Counter
from .graph import SECTION_TYPES
from selfgraph.extraction.chunking import chunk_by

TYPE_TO_SEC = {t: n for n, (t, _) in SECTION_TYPES.items()}
STOP = set("""a an the of in on for to and or with without is are was were be been being by as at from that this
these those it its their there what which who whom whose when where why how does do did can could should would may
might will shall any all some each per than then into about over under between during patient patients use used using
drug drugs medication medicine recommended recommendation recommendations advised advise approach information label
specific specified provided mentioned given if not no other such individuals people cases case taking take i my me
you your we our""".split())
WORD = re.compile(r"[a-z0-9]+")
SECHEAD = re.compile(r"\)\s*>\s*(\d+|0)\b")
HEADER = re.compile(r"\(label effective (\d{4}-\d{2}-\d{2})\)")


class Engine:
    def __init__(self, graph, idf_texts, refuse_threshold=4.0, llm=None, k_passages=6, use_learned=True,
                 ontology=None, versions=None, hybrid=None, route_bonus=4.0, kw_weight=1.5):  # chosen on dev half A, confirmed on half B after the section fix (bench/runs/tune_route.json; v1 run picked 2.0)
        # one HydraDB graph in production, or a list of local Kuzu shards; self.g is the shard holding the current drug
        self.graphs = graph if isinstance(graph, list) else [graph]
        self._cur, self._home = __import__("threading").local(), {}
        self.pool = __import__("concurrent.futures").futures.ThreadPoolExecutor(len(self.graphs))
        self.llm, self.th, self.k = llm, refuse_threshold, k_passages
        self.onto = ontology or self.graphs[0]
        self.hybrid, self.bonus, self.kw_w = hybrid, route_bonus, kw_weight
        # the exact markdown each label version was inserted with, keyed by its LabelVersion id
        # name index: every drug name, brand and generic alias -> drug id (exact phrase match in the question)
        self.alias = {}
        from . import labels as _labels
        for sid, vs in (versions or {}).items():
            v = vs[-1]
            for n in [v.drug_name] + _labels.names(sid)[0]:
                key = " ".join(WORD.findall(n.lower()))
                if 3 < len(key) < 60:
                    self.alias.setdefault(key, f"drug:{v.drug_id}")
        self.vtext = {f"labelversion:{v.drug_id}-{v.effective.isoformat()}": v for vs in (versions or {}).values() for v in vs}
        df = Counter(s for t in idf_texts for s in {w[:6] for w in WORD.findall(t.lower())})
        n = len(idf_texts)
        self.idf = lambda s: math.log((n + 1) / (df.get(s, 0) + 1))
        self._text = {}
        rp = __import__("pathlib").Path(__file__).resolve().parents[1] / "learned_rules.json"
        self.rules = json.loads(rp.read_text())["rules"] if rp.exists() and use_learned else {}

    @property
    def g(self):
        return getattr(self._cur, "g", None) or self.graphs[0]

    def use(self, drug):
        """Point self.g at the graph that holds this drug's labels."""
        if drug not in self._home:
            for g in self.graphs:
                if list(getattr(r := g.relations.list(from_entity=drug, type="HAS_LABEL", include_invalidated=True), "items", r)):
                    self._home[drug] = g; break
        self._cur.g = self._home.get(drug, self.graphs[0])
        return drug

    # ---- graph steps ----
    def drug(self, question, hint=None, exact=False):
        """exact=True: a typed medicine name must match a label's name or alias (no closest-sounding guess)."""
        q = hint or question
        words = WORD.findall(q.lower())
        for n in range(min(6, len(words)), 0, -1):  # longest exact name/alias phrase wins
            for i in range(len(words) - n + 1):
                d = self.alias.get(" ".join(words[i:i + n]))
                if d:
                    self.use(d)
                    if d in self._home:
                        return d
        if exact:
            return None
        res = list(self.pool.map(lambda g: g.search(q, types=["Drug"], kinds=["entity"], k=3).hits, self.graphs))
        hits = sorted((h for hs in res for h in hs), key=lambda h: -h.score)
        for h in hits:  # skip link-only placeholders: the drug must have a label in some graph
            self.use(h.id)
            if h.id in self._home:
                return h.id
        return None

    def version(self, drug, as_of=None):
        """The label version in force: the current HAS_LABEL, or the latest one effective on/before as_of."""
        rels = self.g.relations.list(from_entity=drug, type="HAS_LABEL", include_invalidated=bool(as_of))
        items = list(getattr(rels, "items", rels))
        if as_of:
            items = [r for r in items if r.properties.get("effective", "") <= str(as_of)[:10]]
        else:
            items = [r for r in items if r.is_current]
        return max(items, key=lambda r: r.properties.get("effective", "")).to_entity if items else None

    def sections(self, lv):
        rels = self.g.relations.list(from_entity=lv, type="HAS_SECTION")
        return {r.to_entity.split(":")[0]: r.to_entity for r in getattr(rels, "items", rels)}

    def passages(self, lv, secs):
        """Every passage of this label version, tagged with its section type (graph walk, cached)."""
        if lv not in self._text:
            num2typ = {str(n): t.lower() for n, (t, _) in SECTION_TYPES.items()}
            v = self.vtext.get(lv)
            if v is not None:
                # the version's own stored source text, passage by passage, tagged with its section
                # (SelfGraph's retrieve returns at most 6 passages per call, and has no call to read a source back)
                out = [(num2typ.get(num, "other"), c) for num in sorted(v.sections, key=int) for c in v.sections[num]]
            else:  # fallback: graph walk per section (capped at 6 passages each by SelfGraph)
                out = []
                for typ, sid in secs.items():
                    r = self.g.retrieve(entity_ids=[sid], depth=0, numbered=True, budget_tokens=10**7)
                    out += [(typ, e.text) for e in r.evidence if e.kind == "passage"]
            self._text[lv] = out
        return self._text[lv]

    def rank_base(self, lv, P, question, dname=()):
        """Score passages inside one version: hybrid BM25+dense when available, else in-version BM25."""
        kw = self._kw(P, question, dname)
        if self.hybrid is not None and P:
            v = self.vtext.get(lv)
            sid = v.set_id if v is not None and v.source == "fdarxbench" else None
            h = self.hybrid.scores(lv, [t for _, t in P], question, sid)
            m, sd = sum(kw) / len(kw), (sum((x - sum(kw) / len(kw)) ** 2 for x in kw) / len(kw)) ** 0.5
            return [float(h[i]) + self.kw_w * (kw[i] - m) / (sd + 1e-9) for i in range(len(P))]
        return kw

    def _kw(self, P, question, dname=()):
        """In-version BM25 with the drug's own name removed from the query, IDF from the whole label library."""
        qs = [w for w in WORD.findall(question.lower()) if w not in STOP and w not in dname]
        toks = [[w for w in WORD.findall(t.lower())] for _, t in P]
        avg = sum(map(len, toks)) / max(len(toks), 1)
        def bm25(tk):
            c = Counter(tk); return sum(self.idf(w[:6]) * c[w] * 2.2 / (c[w] + 1.2 * (0.25 + 0.75 * len(tk) / avg)) for w in qs if c[w])
        return [bm25(tk) for tk in toks]

    # ---- the pipeline ----
    def change_notes(self, lv, question, routed_l):
        try:
            rels = self.g.relations.list(from_entity=lv, type="CHANGED")
        except Exception:
            return []
        eff = lv[-10:]
        qw = set(WORD.findall(question.lower()))
        out = []
        for r in getattr(rels, "items", rels):
            pr = r.properties or {}
            what, sec = str(pr.get("what") or ""), r.to_entity.split(":")[0].lower()
            ww = {w for w in WORD.findall(what.lower()) if len(w) >= 4}
            if (ww & qw) or (sec in routed_l and not ww - set(sec.split("_"))):
                act = "REMOVED from" if pr.get("removed") else "added or changed in"
                out.append(f"[Label change note, label effective {eff}] \"{what}\" was {act} the "
                           f"{sec.replace('_', ' ').title()} section on {pr.get('date')}.")
        return out[:2]

    def ask(self, question, drug_hint=None, as_of=None, answer=True):
        t0, trace = time.perf_counter(), {}
        lap = lambda k: trace.setdefault("timing_s", {}).__setitem__(k, round(time.perf_counter() - t0, 3))
        drug = self.drug(question, drug_hint); trace["drug"] = drug; lap("drug")
        if not drug:
            return {"verdict": "no_drug", "answer": "I couldn't find that medicine in the label library.", "trace": trace}
        lv = self.version(drug, as_of); trace["label_version"] = lv
        if not lv:
            return {"verdict": "no_label_on_date", "answer": f"The library has no label for this medicine in force on {as_of}.",
                    "trace": trace, "latency_s": round(time.perf_counter() - t0, 3), "cost_usd": 0.0}
        lap("version"); secs = self.sections(lv); lap("sections")
        rep = self.onto.check_answerable(question)   # schema ontology: which label sections does the question mean?
        routed = list(dict.fromkeys(m for t in rep.terms if t.status in ("type", "schema_only") for m in t.matches if m.lower() in secs))
        qwords = set(WORD.findall(question.lower()))
        routed += [sec for w, sec in self.rules.items() if w in qwords and sec.lower() in secs and sec not in routed]
        trace["learned_rules_used"] = [w for w in self.rules if w in qwords]
        trace["routed_sections"] = routed; lap("check_answerable")
        # label-is-silent decision (code, not the LLM)
        P = self.passages(lv, secs)
        text = " ".join(t for _, t in P).lower(); lap("passages")
        dname = set(WORD.findall(lv.split(":")[1].rsplit("-", 3)[0].replace("_", " ")))
        missing = []
        for t in [t.term for t in rep.terms if t.status == "missing"]:
            for w in WORD.findall(t.lower()):
                if w in STOP or len(w) < 3 or w.isdigit() or w in dname: continue
                if w[:6] not in text:
                    missing.append((w, round(self.idf(w[:6]), 2)))
        score = sum(i for _, i in missing)
        trace["silent_terms"], trace["silent_score"] = missing, round(score, 2)
        if score > self.th:
            return {"verdict": "label_silent", "answer": "The label doesn't say this.",
                    "trace": trace, "latency_s": round(time.perf_counter() - t0, 3), "cost_usd": 0.0}
        # context: passages of THIS version only; routed sections first, then BM25 within the version
        routed_l = {r.lower() for r in routed}
        base = self.rank_base(lv, P, question, dname)
        order = sorted(range(len(P)), key=lambda i: -(base[i] + (self.bonus if P[i][0] in routed_l else 0)))
        trace["route_bonus"] = self.bonus
        passages = [P[i][1] for i in order[: self.k]]
        # The version's own CHANGED edges (from the label's "Recent Major Changes"): when the question names what
        # changed, the dated change note goes in as a cited passage, so "removed in 9/2026" can be answered.
        # Only newer label versions carry CHANGED edges, so benchmark answers (pinned to v1) never see these.
        notes = self.change_notes(lv, question, routed_l)
        if notes:
            passages = notes + passages
            trace["change_notes"] = notes
        trace["passages"] = len(passages)
        out = {"verdict": "answer", "context": passages, "trace": trace}
        if answer and self.llm:
            numbered = "\n\n".join(f"[{i+1}] {p}" for i, p in enumerate(passages))
            text_ans, rec = self.llm([
                {"role": "system", "content": "Answer ONLY from the numbered FDA label passages. Cite passages as [n] after each sentence. If the passages do not contain the answer, reply exactly: Information not found!"},
                {"role": "user", "content": f"Passages:\n{numbered}\n\nQuestion: {question}"}])
            out["answer"], out["cost_usd"] = text_ans, rec["cost_usd"]
            out["llm"] = rec
        out["latency_s"] = round(time.perf_counter() - t0, 3)
        return out


def changes_for(engine, drug):
    """Versions of a drug's label and what each newer version changed, from the graph."""
    engine.use(drug); g = engine.g
    rels = g.relations.list(from_entity=drug, type="HAS_LABEL", include_invalidated=True)
    versions = sorted(({"version": r.to_entity, "effective": r.properties.get("effective"), "current": r.is_current}
                       for r in getattr(rels, "items", rels)), key=lambda x: x["effective"] or "")
    out = []
    for i, v in enumerate(versions):
        ch = g.relations.list(from_entity=v["version"], type="CHANGED")
        items = [{"section": c.to_entity.split(":")[0], "what": c.properties.get("what"),
                  "removed": c.properties.get("removed"), "date": c.properties.get("date")}
                 for c in getattr(ch, "items", ch)]
        out.append({**v, "changes": items})
    return out


def compare_section(engine, drug, section_type):
    """Old vs current text of one section (e.g. 'contraindications')."""
    vs = changes_for(engine, drug)
    res = []
    for v in vs:
        secs = engine.sections(v["version"])
        sid = secs.get(section_type.lower())
        text = []
        if sid:
            r = engine.g.retrieve(entity_ids=[sid], depth=0, numbered=True, budget_tokens=10**6)
            text = [e.text for e in r.evidence if e.kind == "passage"]
        res.append({"effective": v["effective"], "current": v["current"], "passages": text})
    return res


def check_meds(engine, names_):
    """Pairwise interaction links among a med list, each with the label sentence that says so."""
    ids = [(n, engine.drug(n, exact=True)) for n in names_]  # never swap a medicine for a similar-sounding one
    found, pairs = [d for _, d in ids if d], []
    for a in found:
        engine.use(a)
        rels = engine.g.relations.list(from_entity=a, type="INTERACTS_WITH")
        for r in getattr(rels, "items", rels):
            if r.to_entity in found and r.to_entity != a:
                pairs.append({"label_of": a, "mentions": r.to_entity, "quote": r.properties.get("quote"),
                              "section": r.properties.get("section"), "label_effective": r.properties.get("label_effective")})
    return {"resolved": [{"asked": n, "drug": d} for n, d in ids], "interactions": pairs}


def donate_check(engine, name):
    """Can I donate blood on this medicine? Graph: Drug -DEFERS_DONATION-> DeferralRule (AABB list)."""
    import json
    from .interactions import DEFERRAL
    drug = engine.drug(name, exact=True)
    out = {"asked": name, "drug": drug, "rules": []}
    drug and engine.use(drug)
    if drug:
        rels = engine.g.relations.list(from_entity=drug, type="DEFERS_DONATION")
        for r in getattr(rels, "items", rels):
            e = engine.g.entities.get(r.to_entity)
            out["rules"].append({"rule": e.name, **(e.properties or {})})
    if not out["rules"]:  # medicine outside the label library: match the list directly
        d = json.loads(DEFERRAL.read_text()); n = name.lower().strip()
        for r in d["rules"]:
            if n and any(n in k.lower() or k.lower() in n for k in r["generic"] + r["brands"] if len(k) > 3):
                out["rules"].append({"rule": f"{r['group']}: {', '.join(r['brands'] + r['generic'])}", "wait": r["wait"],
                                     "group": r["group"], "check_source": bool(r.get("check_source")), "url": d["url"]})
    d = json.loads(DEFERRAL.read_text())
    out["source"], out["url"], out["notice"] = d["source"], d["url"], d["notice"]
    return out


def _all_rels(g, **kw):
    """Every relation matching kw, following SelfGraph's page cursor (pages default to 50)."""
    out, cur = [], None
    while True:
        p = g.relations.list(limit=500, cursor=cur, **kw)
        out += getattr(p, "items", p)
        cur = getattr(p, "next_cursor", None)
        if not cur:
            return out


_MONTHS = {m.lower(): i for i, m in enumerate(
    "January February March April May June July August September October November December".split(), 1)}


def feed_query(graphs, question):
    """Read a change-feed question into filters: a section name, a month or year, and a drug class known to the graph."""
    from .labels import SECTION_NAMES
    q = question.lower()
    sec = max((n for n, s in SECTION_NAMES.items() if s.lower() in q), key=lambda n: len(SECTION_NAMES[n]), default=None)
    m = re.search(r"\b(" + "|".join(_MONTHS) + r")\s+((?:19|20)\d{2})\b", q)
    period = f"{m.group(2)}-{_MONTHS[m.group(1)]:02d}" if m else (re.search(r"\b(?:19|20)\d{2}\b", q) or [None])[0]
    classes = {e for g in graphs for e in _class_names(g)}
    cls = max((c for c in classes if c.lower() in q), key=len, default=None)
    return {"section": sec, "period": period, "drug_class": cls}


def _class_names(g):
    names = {}
    for r in _all_rels(g, type="IN_CLASS"):
        if r.to_entity not in names:
            e = g.entities.get(r.to_entity)
            names[r.to_entity] = e.name if e else r.to_entity
    return names.values()


def _changed_rels(g, version_ids=None):
    """CHANGED relations: one indexed lookup per label version when the versions are known (fast on HydraDB, where a
    type-wide scan over the whole graph hits the 30 s query timeout), else a paged type-wide scan (fine on Kuzu)."""
    if version_ids is None:
        return _all_rels(g, type="CHANGED")
    out = []
    for lv in version_ids:
        out += _all_rels(g, from_entity=lv, type="CHANGED")
    return out


def change_feed(graphs, section=None, period=None, drug_class=None, version_ids=None):
    """Every label change the FDA lists, across ALL labels, from CHANGED relations: filter by section number,
    'YYYY' or 'YYYY-MM', and drug class. Returns rows plus numbered context lines that show what was counted."""
    from .labels import SECTION_NAMES
    sec_of = {t.lower(): n for n, (t, _) in SECTION_TYPES.items()}
    rows = []
    for g in graphs:
        in_class = None
        if drug_class:
            in_class = set()
            for r in _all_rels(g, type="IN_CLASS"):
                e = g.entities.get(r.to_entity)
                if e and e.name.lower() == drug_class.lower():
                    in_class.add(r.from_entity)
        names = {}
        for r in _changed_rels(g, version_ids):
            num = sec_of.get(r.to_entity.split(":")[0])
            date_ = r.properties.get("date") or ""
            if section and num != section:
                continue
            if period and not date_.startswith(period):
                continue
            drug = "drug:" + r.from_entity.split(":", 1)[1].rsplit("-", 3)[0]
            if in_class is not None and drug not in in_class:
                continue
            if r.from_entity not in names:
                e = g.entities.get(r.from_entity)
                names[r.from_entity] = e.name.rsplit(" label ", 1)[0] if e else drug
            rows.append({"drug": names[r.from_entity], "section": num, "section_name": SECTION_NAMES.get(num, num),
                         "date": date_, "removed": bool(r.properties.get("removed")), "label_version": r.from_entity, "drug_id": drug})
    rows.sort(key=lambda x: (x["drug"].lower(), x["date"], x["section"] or ""))
    drugs = sorted({r["drug"] for r in rows}, key=str.lower)
    filt = ", ".join(f for f in [section and f"section {section} {SECTION_NAMES.get(section, '')}", period and f"dated {period}",
                                 drug_class and f"class {drug_class}"] if f) or "no filter"
    ctx = [f"LabelProof change feed over every label in the library ({filt}): {len(drugs)} drugs match: "
           + (", ".join(drugs) if drugs else "none") + "."]
    ctx += [f"[{r['drug']} label] Recent Major Change: {r['section_name']} (section {r['section']})"
            f"{' removed' if r['removed'] else ''}, dated {r['date']}" for r in rows]
    return {"filters": {"section": section, "period": period, "drug_class": drug_class}, "drugs": drugs, "rows": rows, "context": ctx}
