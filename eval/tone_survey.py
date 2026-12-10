#!/usr/bin/env python3
"""글 종류별 말투 조사: 한국어 개발 글의 문장 끝(문체)을 센다.

  python3 eval/tone_survey.py fetch     # eval/tone-survey/sources.json대로 받아 eval/corpus/tone-survey/에 둔다
  python3 eval/tone_survey.py measure   # 받은 글을 세어 eval/tone-survey/results.json에 쓴다(수치와 해시만)
  python3 eval/tone_survey.py render    # docs/tone-research.md의 생성 구간을 채운다
  python3 eval/tone_survey.py verify    # 수집 규칙·판정·생성 구간을 다시 계산해 같은지 본다

- 받은 글은 eval/corpus/ 아래에만 둔다(.gitignore). 저장소에는 URL, 해시, 문장 수만 남긴다.
- 웹 페이지는 robots.txt가 허용한 경로만 받는다. 호스트마다 한 번에 하나씩, 정한 간격을 두고 요청한다.
- 문장 분류는 hangul_lint의 분류를 그대로 쓴다. 조사에서만 '~세요'와 반말(추정)을 따로 센다.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import xml.etree.ElementTree as ET
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "linter"))

from hangul_lint import __version__ as LINT_VERSION  # noqa: E402
from hangul_lint.config import find_config, load_config  # noqa: E402
from hangul_lint.document import Document  # noqa: E402
from hangul_lint.engine import lint_text  # noqa: E402
from hangul_lint.segment import SEYO, tail  # noqa: E402

SURVEY = ROOT / "eval" / "tone-survey"
SOURCES = SURVEY / "sources.json"
RESULTS = SURVEY / "results.json"
CACHE = ROOT / "eval" / "corpus" / "tone-survey"
FETCH_LOG = CACHE / "fetch.json"
DOC = ROOT / "docs" / "tone-research.md"

SENT = ("HANDA", "HAPSYO", "HAEYO", "BANMAL")
FRAG = ("NOMINAL", "NOUNSTOP", "FRAGMENT")
COUNTED = SENT + ("SEYO",) + FRAG + ("QUESTION",)
STYLE_OF = {"HANDA": "handa", "HAPSYO": "hapnida", "HAEYO": "haeyo", "BANMAL": "banmal"}
STYLE_KO = {"handa": "한다체", "hapnida": "합니다체", "haeyo": "해요체", "banmal": "반말(추정)",
            "gaejosik": "개조식", "unclear": "뚜렷하지 않음", None: "-"}
# 검사기가 문장형으로 분류하지 못한 끝맺음 가운데 흔한 반말 어미(추정)
BANMAL = re.compile(
    r"(?:(?:었|았|했|됐|였|겠)어|(?:거|건|게|이)야|잖아|거든|는데|던데|더라|구나|(?:하|되|있|없|맞|좋|않|겠)지|해|돼|봐|줘|네|냐)$")
LINE_TAIL = re.compile(r"[\sㅋㅎㅠㅜㄷㅇ~^;]+$")
BLOCK = re.compile(r"<!-- tone-survey:begin ([\w-]+) -->\n.*?<!-- tone-survey:end \1 -->", re.S)


# ── 받기 ───────────────────────────────────────────────────────────


class Fetcher:
    """호스트마다 한 번에 하나씩, 간격을 두고 요청한다. robots.txt가 막은 경로는 받지 않는다."""

    def __init__(self, ua: str, delay: float, timeout: float):
        self.ua, self.delay, self.timeout = ua, delay, timeout
        self.locks: dict[str, threading.Lock] = {}
        self.last: dict[str, float] = {}
        self.robots: dict[str, tuple[urllib.robotparser.RobotFileParser | None, dict]] = {}
        self.guard = threading.Lock()

    def _lock(self, host: str) -> threading.Lock:
        with self.guard:
            return self.locks.setdefault(host, threading.Lock())

    def _raw(self, url: str, accept: str) -> tuple[int | str, str]:
        host = urllib.parse.urlsplit(url).netloc
        with self._lock(host):
            wait = self.last.get(host, 0) + self.delay - time.time()
            if wait > 0:
                time.sleep(wait)
            req = urllib.request.Request(url, headers={"User-Agent": self.ua, "Accept": accept,
                                                       "Accept-Language": "ko-KR,ko;q=0.9"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    return r.status, r.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                return e.code, ""
            except Exception as e:  # 시간 초과, 연결 실패
                return type(e).__name__, ""
            finally:
                self.last[host] = time.time()

    def robots_for(self, url: str) -> dict:
        parts = urllib.parse.urlsplit(url)
        host = parts.netloc
        with self.guard:
            known = self.robots.get(host)
        if known:
            return known[1]
        robots_url = f"{parts.scheme}://{host}/robots.txt"
        status, text = self._raw(robots_url, "text/plain")
        rp = None
        if status == 200:
            rp = urllib.robotparser.RobotFileParser()
            rp.parse(text.splitlines())
        info = {"url": robots_url, "status": status,
                "crawl_delay": (rp.crawl_delay(self.ua) if rp else None)}
        with self.guard:
            self.robots[host] = (rp, info)
        return info

    def allowed(self, url: str) -> bool:
        self.robots_for(url)
        rp = self.robots[urllib.parse.urlsplit(url).netloc][0]
        return rp is None or rp.can_fetch(self.ua, url)

    def get(self, url: str, accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"):
        info = self.robots_for(url)
        if not self.allowed(url):
            return "robots", ""
        if info.get("crawl_delay") and info["crawl_delay"] > self.delay:
            self.delay = float(info["crawl_delay"])
        return self._raw(url, accept)


# ── 글 뽑기 ────────────────────────────────────────────────────────

VOID = {"br", "img", "hr", "input", "meta", "link", "wbr", "source", "area", "col", "embed", "param", "track"}
SKIP = {"script", "style", "noscript", "pre", "code", "table", "figure", "svg", "button", "iframe", "select",
        "textarea", "form"}
NEWLINE = {"p", "div", "br", "ul", "ol", "tr", "section", "article", "blockquote", "dd", "dt", "header", "footer"}


class Extract(HTMLParser):
    """선택자(tag.class, *.class)에 맞는 요소마다 글자를 줄 단위로 모은다. 선택자가 없으면 문서 전체."""

    def __init__(self, select: str | None = None):
        super().__init__(convert_charrefs=True)
        self.tag, _, self.cls = (select or "").partition(".")
        self.whole = not select
        self.blocks: list[list[str]] = [[]] if self.whole else []
        self.depth = 0  # 맞은 요소와 같은 태그가 몇 겹 열렸는지
        self.root_tag = ""
        self.skip = 0

    def _match(self, tag: str, attrs) -> bool:
        if self.whole or self.depth:
            return False
        cls = (dict(attrs).get("class") or "").split()
        return (self.tag in ("*", tag)) and self.cls in cls

    @property
    def inside(self) -> bool:
        return self.whole or self.depth > 0

    def handle_starttag(self, tag, attrs):
        if self._match(tag, attrs):
            self.blocks.append([])
            self.root_tag, self.depth = tag, 1
            return
        if self.depth and tag == self.root_tag:
            self.depth += 1
        if not self.inside:
            return
        if tag in SKIP and tag not in VOID:
            self.skip += 1
        if self.skip:
            return
        if tag == "li":
            self.blocks[-1].append("\n- ")
        elif re.fullmatch(r"h[1-6]", tag):
            self.blocks[-1].append("\n# ")
        elif tag in NEWLINE:
            self.blocks[-1].append("\n")

    def handle_endtag(self, tag):
        if not self.inside:
            return
        if tag in SKIP and tag not in VOID and self.skip:
            self.skip -= 1
            return
        if not self.skip and (tag in NEWLINE or tag == "li" or re.fullmatch(r"h[1-6]", tag)):
            self.blocks[-1].append("\n")
        if self.depth and tag == self.root_tag:
            self.depth -= 1

    def handle_data(self, data):
        if self.inside and not self.skip:
            self.blocks[-1].append(data)

    def texts(self) -> list[str]:
        out = []
        for b in self.blocks:
            lines = [re.sub(r"[ \t ]+", " ", x).strip() for x in "".join(b).split("\n")]
            text = "\n".join(x for x in lines if x and x not in ("-", "#"))
            if text:
                out.append(text)
        return out


def extract(html_text: str, select: str | None = None) -> list[str]:
    p = Extract(select)
    p.feed(html_text)
    p.close()
    return p.texts()


def feed_items(xml_text: str) -> list[dict]:
    """RSS·Atom 항목의 링크, 제목, 본문."""
    root = ET.fromstring(xml_text.encode("utf-8"))
    out = []
    for it in root.iter("item"):
        out.append({"link": (it.findtext("link") or "").strip(),
                     "content": it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
                     or it.findtext("description") or ""})
    atom = "{http://www.w3.org/2005/Atom}"
    for it in root.iter(f"{atom}entry"):
        link = it.find(f"{atom}link")
        out.append({"link": (link.get("href") if link is not None else "").strip(),
                     "content": it.findtext(f"{atom}content") or it.findtext(f"{atom}summary") or ""})
    return out


def nuxt_text(html_text: str) -> str:
    """Nuxt 페이지(__NUXT_DATA__)에 든 문자열 가운데 한글이 가장 많은 것(본문)."""
    m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', html_text, re.S)
    if not m:
        return ""
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return ""
    strings = [x for x in data if isinstance(x, str)]
    best = max(strings, key=lambda s: len(re.findall(r"[가-힣]", s)), default="")
    return "\n".join(extract(best)) if "<" in best else best


# ── 세기 ───────────────────────────────────────────────────────────


def as_lines(text: str) -> str:
    """커뮤니티 글: 한 줄을 한 문장으로 본다. 줄 끝 표시(ㅋ·ㅎ·ㅠ·~)는 뗀다."""
    out = []
    for line in text.splitlines():
        s = LINE_TAIL.sub("", line.strip())
        if s and not s.endswith((".", "?", "!", "…", ":")):
            s += "."
        out.append(s)
    return "\n".join(out)


def classify_text(text: str, lines: bool = False) -> Counter:
    doc = Document.from_text(as_lines(text) if lines else text)
    c: Counter = Counter()
    for i, s in enumerate(doc.sentences):
        if doc.units[s.unit].kind not in ("para", "quote", "list"):
            continue
        cls = doc.sentence_class(i)
        core = tail(doc.sentence_text(i))[0]
        if cls == "HAPSYO" and SEYO.search(core):
            cls = "SEYO"
        elif cls in ("NOUNSTOP", "FRAGMENT") and BANMAL.search(core):
            cls = "BANMAL"
        if cls in COUNTED:
            c[cls] += 1
    return c


def korean_sentences(c: Counter) -> int:
    return sum(c[k] for k in COUNTED)


def doc_style(c: dict, rules: dict) -> tuple[bool, str | None, bool]:
    """(개조식 문서인가, 60% 이상 쓴 문체, 문체를 따질 만큼 문장형 끝맺음이 있는가)."""
    s = sum(c.get(k, 0) for k in SENT)
    f = sum(c.get(k, 0) for k in FRAG)
    gaejo = (s + f) > 0 and f / (s + f) >= rules["gaejosik_share"]
    if s < rules["min_sentences"]:
        return gaejo, None, False
    top = max(SENT, key=lambda k: c.get(k, 0))
    return gaejo, (STYLE_OF[top] if c.get(top, 0) / s >= rules["sentence_share"] else None), True


def summarize(results: dict, src: dict) -> tuple[dict, dict]:
    rules = src["rules"]
    docs: dict[str, list[dict]] = {t: [] for t in src["types"]}
    for s in src["sources"]:
        r = results["sources"].get(s["id"]) or {}
        for it in r.get("items", []):
            if it.get("counts") is not None:
                docs[s["type"]].append(it["counts"])
        for it in r.get("comments", []):
            if it.get("counts") is not None:
                docs[s["comment_type"]].append(it["counts"])
    summary, decision = {}, {}
    for t, cs in docs.items():
        total: Counter = Counter()
        for c in cs:
            total.update(c)
        styles = [doc_style(c, rules["document"]) for c in cs]
        gaejo = sum(1 for g, _, _ in styles if g)
        eligible = [st for _, st, ok in styles if ok]
        reg = Counter(x for x in eligible if x)
        summary[t] = {"docs": len(cs), "sentences": {k: total.get(k, 0) for k in COUNTED},
                      "gaejosik_docs": gaejo, "eligible_docs": len(eligible),
                      "style_docs": {k: reg.get(k, 0) for k in ("handa", "hapnida", "haeyo", "banmal")}}
        if not cs:
            decision[t] = {"style": None, "share": None}
        elif gaejo / len(cs) >= rules["type_share"]:
            decision[t] = {"style": "gaejosik", "share": round(gaejo / len(cs), 3)}
        elif eligible and reg and max(reg.values()) / len(eligible) >= rules["type_share"]:
            k = max(reg, key=reg.get)
            decision[t] = {"style": k, "share": round(reg[k] / len(eligible), 3)}
        else:
            best = max(reg.values()) / len(eligible) if eligible and reg else 0
            decision[t] = {"style": "unclear", "share": round(best, 3)}
    return summary, decision


# ── fetch ──────────────────────────────────────────────────────────


def _save(sid: str, idx: int, text: str, suffix: str = "") -> str:
    d = CACHE / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{idx:02d}{suffix}.txt").write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _keep(text: str, lines: bool, need: int) -> bool:
    return korean_sentences(classify_text(text, lines)) >= need


def fetch_source(s: dict, fx: Fetcher, rules: dict) -> dict:
    kind, sid, n = s["kind"], s["id"], s.get("n", 0)
    need = rules["min_korean_sentences"]
    log: dict = {"items": [], "comments": [], "tried": []}
    if kind == "excluded":
        log["status"] = s.get("note", "제외")
        return log
    if kind == "local_file":
        text = (ROOT / s["path"]).read_text(encoding="utf-8")
        log["items"].append({"url": s["path"], "status": 200, "sha256": _save(sid, 1, text)})
        return log
    if kind == "local_glob":
        files = sorted(ROOT.glob(s["glob"]))
        if not files:
            log["status"] = "말뭉치가 없음"
            return log
        random.Random(s["seed"]).shuffle(files)
        for f in files:
            if len(log["items"]) >= n:
                break
            text = f.read_text(encoding="utf-8")
            rel = f.relative_to(ROOT).as_posix()
            if not _keep(text, False, need):
                log["tried"].append({"url": rel, "status": "short"})
                continue
            log["items"].append({"url": rel, "status": 200, "sha256": _save(sid, len(log["items"]) + 1, text)})
        return log
    if kind == "github_readme":
        for repo in s["repos"]:
            if len(log["items"]) >= n:
                break
            api = (f"https://api.github.com/repos/{repo}/commits?path=README.md"
                   f"&until={s['before']}&per_page=1")
            st, body = fx.get(api, "application/vnd.github+json")
            sha = None
            if st == 200:
                try:
                    sha = (json.loads(body) or [{}])[0].get("sha")
                except (json.JSONDecodeError, IndexError):
                    sha = None
            if not sha:
                log["tried"].append({"url": repo, "status": st if st != 200 else "no-readme"})
                continue
            raw = f"https://raw.githubusercontent.com/{repo}/{sha}/README.md"
            st, text = fx.get(raw, "text/plain")
            if st != 200 or not _keep(text, False, need):
                log["tried"].append({"url": raw, "status": st if st != 200 else "short"})
                continue
            log["items"].append({"url": raw, "status": 200, "sha256": _save(sid, len(log["items"]) + 1, text)})
        return log
    if kind in ("feed", "feed_pages"):
        st, xml_text = fx.get(s["url"], "application/rss+xml,application/atom+xml,application/xml;q=0.9,*/*;q=0.8")
        log["list_status"] = st
        if st != 200:
            return log
        for it in feed_items(xml_text):
            if len(log["items"]) >= n:
                break
            if kind == "feed":
                text = "\n".join(extract(re.sub(r"^\s*<!\[CDATA\[|\]\]>\s*$", "", it["content"])))
                st2 = 200
            else:
                st2, page = fx.get(it["link"])
                text = nuxt_text(page) if st2 == 200 and s.get("extract") == "nuxt" else ""
            if st2 != 200 or not _keep(text, False, need):
                log["tried"].append({"url": it["link"], "status": st2 if st2 != 200 else "short"})
                continue
            log["items"].append({"url": it["link"], "status": 200, "sha256": _save(sid, len(log["items"]) + 1, text)})
        return log
    if kind == "board":
        lines = s.get("lines", False)
        lists = s.get("lists") or [s["list"]]
        per_list = s.get("per_list", n)
        log["list_status"] = []
        for lu in lists:
            st, page = fx.get(lu)
            log["list_status"].append(st)
            if st != 200:
                continue
            chunks = re.split(re.escape(s["row"]), page)[1:] if s.get("row") else [page]
            ids: list[str] = []
            for ch in chunks:
                if any(k in ch[:400] for k in s.get("skip", [])):
                    continue
                for m in re.finditer(s["link"], ch if s.get("row") else page):
                    if m.group(1) not in ids:
                        ids.append(m.group(1))
                    if s.get("row"):
                        break
            got = 0
            for pid in ids:
                if got >= per_list or len(log["items"]) >= n:
                    break
                url = s["url_format"].format(pid)
                st2, html_text = fx.get(url)
                body = "\n".join(extract(html_text, s["body"])) if st2 == 200 else ""
                if st2 != 200 or not _keep(body, lines, need):
                    log["tried"].append({"url": url, "status": st2 if st2 != 200 else "short"})
                    continue
                idx = len(log["items"]) + 1
                log["items"].append({"url": url, "status": 200, "sha256": _save(sid, idx, body)})
                got += 1
                if s.get("comments") and len(log["comments"]) < s.get("max_comments", 0) + 1:
                    cs = []
                    for c in extract(html_text, s["comments"]):
                        if s.get("skip_comment_prefix") and c.startswith(s["skip_comment_prefix"]):
                            continue
                        c = "\n".join(x for x in c.splitlines() if re.search(r"[가-힣]", x))  # 'BEST' 같은 표시 줄은 뺀다
                        if not c:
                            continue
                        if c not in cs:
                            cs.append(c)
                    used = sum(x["n"] for x in log["comments"])
                    cs = cs[: max(0, s.get("max_comments", 0) - used)]
                    if cs:
                        text = "\n\n".join(cs)
                        log["comments"].append({"url": url, "n": len(cs), "sha256": _save(sid, idx, text, ".comments")})
        return log
    raise SystemExit(f"모르는 kind: {kind}")


def cmd_fetch(args) -> int:
    src = json.loads(SOURCES.read_text(encoding="utf-8"))
    fx = Fetcher(src["user_agent"], src["delay_seconds"], src["timeout_seconds"])
    chosen = [s for s in src["sources"] if not args.only or s["id"] in args.only]
    logs: dict = json.loads(FETCH_LOG.read_text(encoding="utf-8")) if (args.only and FETCH_LOG.exists()) else {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch_source, s, fx, src["rules"]): s["id"] for s in chosen}
        for f in cf.as_completed(futs):
            sid = futs[f]
            logs[sid] = f.result()
            print(f"{sid}: 글 {len(logs[sid]['items'])}편, 댓글 묶음 {len(logs[sid]['comments'])}개, "
                  f"건너뜀 {len(logs[sid]['tried'])}", flush=True)
    logs["_robots"] = {host: info for host, (_, info) in fx.robots.items()}
    logs["_fetched"] = time.strftime("%Y-%m-%d")
    CACHE.mkdir(parents=True, exist_ok=True)
    FETCH_LOG.write_text(json.dumps(logs, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


# ── measure·render·verify ─────────────────────────────────────────


def sources_sha1() -> str:
    return hashlib.sha1(SOURCES.read_bytes()).hexdigest()


def classifier_id() -> dict:
    seg = (ROOT / "linter" / "hangul_lint" / "segment.py").read_bytes()
    return {"hangul_lint": LINT_VERSION, "segment_sha1": hashlib.sha1(seg).hexdigest()[:12],
            "banmal": BANMAL.pattern}


def measure_from_cache(src: dict, logs: dict) -> dict:
    out: dict = {}
    for s in src["sources"]:
        lg = logs.get(s["id"]) or {"items": [], "comments": [], "tried": []}
        lines = s.get("lines", False)
        items, comments = [], []
        for idx, it in enumerate(lg["items"], 1):
            text = (CACHE / s["id"] / f"{idx:02d}.txt").read_text(encoding="utf-8")
            items.append({"url": it["url"], "sha256": it["sha256"], "counts": dict(classify_text(text, lines))})
        for it in lg["comments"]:
            idx = next(i for i, x in enumerate(lg["items"], 1) if x["url"] == it["url"])
            text = (CACHE / s["id"] / f"{idx:02d}.comments.txt").read_text(encoding="utf-8")
            comments.append({"url": it["url"], "n": it["n"], "sha256": it["sha256"],
                             "counts": dict(classify_text(text, True))})
        out[s["id"]] = {"items": items, "comments": comments, "tried": lg.get("tried", []),
                        "status": lg.get("status"), "list_status": lg.get("list_status")}
    return out


def cmd_measure(args) -> int:
    src = json.loads(SOURCES.read_text(encoding="utf-8"))
    logs = json.loads(FETCH_LOG.read_text(encoding="utf-8"))
    results = {"sources_sha1": sources_sha1(), "classifier": classifier_id(), "fetched": logs.get("_fetched"),
               "robots": logs.get("_robots", {}), "sources": measure_from_cache(src, logs)}
    results["summary"], results["decision"] = summarize(results, src)
    RESULTS.write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for t, d in results["decision"].items():
        print(f"{src['types'][t]}: {STYLE_KO[d['style']]} ({d['share']})")
    return 0


def _pct(n: int, total: int) -> str:
    return f"{n / total * 100:.0f}%" if total else "-"


def block_by_type(results: dict, src: dict) -> str:
    lines = ["| 글 종류 | 문서 | 문장 | 한다체 | 합니다체 | 해요체 | '~세요' | 반말(추정) | 명사형·개조식 | 판정 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for t, name in src["types"].items():
        sm, d = results["summary"][t], results["decision"][t]
        c = sm["sentences"]
        total = sum(c[k] for k in SENT + ("SEYO",) + FRAG)
        frag = sum(c[k] for k in FRAG)
        lines.append(f"| {name} | {sm['docs']} | {total:,} | {_pct(c['HANDA'], total)} | {_pct(c['HAPSYO'], total)} | "
                     f"{_pct(c['HAEYO'], total)} | {_pct(c['SEYO'], total)} | {_pct(c['BANMAL'], total)} | "
                     f"{_pct(frag, total)} | {STYLE_KO[d['style']]} |")
    return "\n".join(lines)


def block_decision(results: dict, src: dict) -> str:
    lines = ["| 글 종류 | 개조식 문서 | 문체를 따질 수 있는 문서 | 한다체 | 합니다체 | 해요체 | 반말(추정) | 판정 |",
             "|---|---|---|---|---|---|---|---|"]
    for t, name in src["types"].items():
        sm, d = results["summary"][t], results["decision"][t]
        sd = sm["style_docs"]
        share = f" ({d['share'] * 100:.0f}%)" if d.get("share") is not None and d["style"] not in (None, "unclear") else ""
        lines.append(f"| {name} | {sm['gaejosik_docs']}/{sm['docs']} | {sm['eligible_docs']} | {sd['handa']} | "
                     f"{sd['hapnida']} | {sd['haeyo']} | {sd['banmal']} | {STYLE_KO[d['style']]}{share} |")
    return "\n".join(lines)


def block_by_source(results: dict, src: dict) -> str:
    lines = ["| 출처 | 글 종류 | 글 | 댓글 | 문장 | 한다체 | 합니다체 | 해요체 | 반말(추정) | 명사형·개조식 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for s in src["sources"]:
        r = results["sources"][s["id"]]
        if s["kind"] == "excluded":
            lines.append(f"| {s['name']} | {src['types'][s['type']]} | 제외 | - | - | - | - | - | - | - |")
            continue
        c: Counter = Counter()
        for it in r["items"] + r["comments"]:
            c.update(it["counts"])
        total = sum(c[k] for k in SENT + ("SEYO",) + FRAG)
        ncom = sum(x["n"] for x in r["comments"])
        lines.append(f"| {s['name']} | {src['types'][s['type']]} | {len(r['items'])} | {ncom or '-'} | {total:,} | "
                     f"{_pct(c['HANDA'], total)} | {_pct(c['HAPSYO'] + c['SEYO'], total)} | {_pct(c['HAEYO'], total)} | "
                     f"{_pct(c['BANMAL'], total)} | {_pct(sum(c[k] for k in FRAG), total)} |")
    return "\n".join(lines)


def block_method(results: dict, src: dict) -> str:
    ok = [s for s in src["sources"] if s["kind"] != "excluded"]
    docs = sum(len(results["sources"][s["id"]]["items"]) for s in ok)
    coms = sum(x["n"] for s in ok for x in results["sources"][s["id"]]["comments"])
    sents = sum(sm["sentences"][k] for sm in results["summary"].values() for k in COUNTED)
    return (f"수집일 {results['fetched']}, 출처 {len(ok)}곳, 글 {docs}편, 댓글 {coms}개, "
            f"분류한 문장 {sents:,}개(hangul-lint {results['classifier']['hangul_lint']}의 문장 분류)")


BLOCKS = {"method": block_method, "by-type": block_by_type, "decision": block_decision, "by-source": block_by_source}


def render(text: str, results: dict, src: dict) -> str:
    def sub(m):
        fn = BLOCKS.get(m.group(1))
        return m.group(0) if not fn else (
            f"<!-- tone-survey:begin {m.group(1)} -->\n{fn(results, src)}\n<!-- tone-survey:end {m.group(1)} -->")
    return BLOCK.sub(sub, text)


def cmd_render(args) -> int:
    src = json.loads(SOURCES.read_text(encoding="utf-8"))
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    DOC.write_text(render(DOC.read_text(encoding="utf-8"), results, src), encoding="utf-8")
    print(f"→ {DOC}")
    return 0


def verify(check_cache: bool = True) -> list[str]:
    errs: list[str] = []
    src = json.loads(SOURCES.read_text(encoding="utf-8"))
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    if results["sources_sha1"] != sources_sha1():
        errs.append("sources.json이 수집 뒤에 바뀌었다")
    if (results["summary"], results["decision"]) != summarize(results, src):
        errs.append("요약이나 판정을 다시 계산하면 다르다")
    for s in src["sources"]:
        for it in results["sources"][s["id"]]["items"] + results["sources"][s["id"]]["comments"]:
            if set(it) - {"url", "n", "sha256", "counts"}:
                errs.append(f"{s['id']}: 수치와 해시 말고 다른 항목이 있다")
    if DOC.exists():
        text = DOC.read_text(encoding="utf-8")
        if render(text, results, src) != text:
            errs.append("docs/tone-research.md의 생성 구간이 results.json과 다르다(render를 다시 돌린다)")
        cp = find_config(DOC)
        res = lint_text(text, str(DOC), load_config(cp).for_file(DOC) if cp else load_config(None), "full")
        if res.findings:
            errs.append(f"docs/tone-research.md 검사: 오류 {len(res.errors)}건, 경고 {len(res.warnings)}건")
    if check_cache and FETCH_LOG.exists():
        logs = json.loads(FETCH_LOG.read_text(encoding="utf-8"))
        again = measure_from_cache(src, logs)
        for sid, r in again.items():
            old = results["sources"][sid]
            if [(x["sha256"], x["counts"]) for x in r["items"] + r["comments"]] != \
                    [(x["sha256"], x["counts"]) for x in old["items"] + old["comments"]]:
                errs.append(f"{sid}: 받은 글로 다시 세면 다르다")
    return errs


def cmd_verify(args) -> int:
    errs = verify(check_cache=not args.no_cache)
    for e in errs:
        print("실패:", e)
    print("통과" if not errs else f"실패 {len(errs)}건")
    return 0 if not errs else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="글 종류별 말투 조사")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch", help="수집 규칙대로 글을 받는다")
    p.add_argument("--only", nargs="*", help="이 출처만 다시 받는다")
    sub.add_parser("measure", help="받은 글을 세어 results.json에 쓴다")
    sub.add_parser("render", help="docs/tone-research.md의 생성 구간을 채운다")
    p = sub.add_parser("verify", help="결과와 문서를 다시 계산해 확인한다")
    p.add_argument("--no-cache", action="store_true", help="받은 글이 없어도 확인한다")
    args = ap.parse_args(argv)
    return {"fetch": cmd_fetch, "measure": cmd_measure, "render": cmd_render, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
