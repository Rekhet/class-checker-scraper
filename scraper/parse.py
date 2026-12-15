"""Parse SNU sugang search-result HTML (cc100InterfaceSrch).

The Excel export (excel.py) is the source of the catalog + exact timing, but it
LAGS on the fast-moving enrollment counts — 장바구니신청 (cart) and 수강신청인원
(applied) — which the live search UI updates immediately. Those volatile numbers
must come from the search HTML, so this module turns one result page into
per-class records (identity + professor/department/credits + applied/quota/
enrolled). The search endpoint is paginated per term and only those columns
are updated.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict, field

from bs4 import BeautifulSoup

import slots

try:
    import lxml  # noqa: F401
    _PARSER = "lxml"
except Exception:
    _PARSER = "html.parser"


@dataclass
class ClassRecord:
    year: str
    shtm_fg: str
    deta_shtm_fg: str
    sbjt_cd: str
    lt_no: str
    subh_cd: str
    name: str
    classification: list[str] = field(default_factory=list)
    professor: str = ""
    department: str = ""
    credits: int | None = None
    quota: int | None = None
    applied: int | None = None
    enrolled: int | None = None
    cart: int | None = None       # 장바구니신청 인원 (volatile; from search results)
    # 취소여석 badge: 1 = the class has cancellation vacancies (was full, seats
    # freed by drops; claimable only in the announced time slots), 0 = badge
    # absent, None = the page carried no state block (old fixtures/HTML).
    cancel_vacancy: int | None = None
    time_blocks: list[dict] = field(default_factory=list)  # exact day/start/end


def _hidden(form_scope, name: str) -> str:
    el = form_scope.find("input", attrs={"name": name})
    if el:
        return el.get("value", "").strip()
    return ""


def _total_count(soup) -> int:
    el = soup.select_one(".search-result-con small em")
    if el and el.text.strip().isdigit():
        return int(el.text.strip())
    return 0


def _int_or_none(s: str):
    m = re.search(r"-?\d+", s or "")
    return int(m.group()) if m else None


def _parse_item(item, year, shtm, deta) -> ClassRecord:
    name = _hidden(item, "sbjtNm")
    rec = ClassRecord(
        year=year or _hidden(item, "openSchyy"),
        shtm_fg=shtm or _hidden(item, "openShtmFg"),
        deta_shtm_fg=deta or _hidden(item, "openDetaShtmFg"),
        sbjt_cd=_hidden(item, "sbjtCd"),
        lt_no=_hidden(item, "ltNo"),
        subh_cd=_hidden(item, "sbjtSubhCd"),
        name=name,
    )
    cname = item.select_one(".course-name")
    if cname:
        rec.classification = re.findall(r"\[([^\]]+)\]", cname.get_text())
        strong = cname.find("strong")
        if strong:
            rec.name = re.sub(r"\s+", " ", strong.get_text(" ", strip=True)) or name
    txts = item.select("ul.course-info li.txt")
    if txts:
        spans = txts[0].find_all("span")
        if len(spans) >= 3:
            rec.professor = spans[0].get_text(strip=True)
            rec.department = spans[1].get_text(strip=True)
    if len(txts) >= 2:
        for span in txts[1].find_all("span", recursive=False):
            t = span.get_text(" ", strip=True)
            em = span.find("em")
            val = em.get_text(strip=True) if em else ""
            if "정원" in t:
                m = re.search(r"(\d+)\s*/\s*(\d+)", val)
                if m:
                    rec.applied = int(m.group(1))
                    rec.quota = int(m.group(2))
            elif "총수강인원" in t:
                rec.enrolled = _int_or_none(val)
            elif "장바구니" in t:
                rec.cart = _int_or_none(val)
            elif "학점" in t:
                rec.credits = _int_or_none(val)
    # The live search page renders the cart count outside the course-info list.
    # It is the text node after <em title="장바구니"></em> in this span.
    cart = item.select_one("span.carts")
    if cart:
        rec.cart = _int_or_none(cart.get_text(" ", strip=True))
    state = item.select_one("li.state")
    if state is not None:
        rec.cancel_vacancy = 1 if "취소여석" in state.get_text() else 0
    rec.time_blocks = slots.parse_blocks(item.get_text(" "))
    return rec


def parse_response(html: str) -> dict:
    """Parse one result page into {total, page_count, classes:[...]}."""
    soup = BeautifulSoup(html, _PARSER)
    year = ""
    el = soup.find("input", id="srchOpenSchyy")
    if el:
        year = el.get("value", "").strip()
    el = soup.find("input", id="srchOpenShtm")
    shtm = deta = ""
    if el:
        combo = el.get("value", "").strip()
        if len(combo) == 20:
            shtm, deta = combo[:10], combo[10:]
    items = soup.select("div.course-info-item")
    classes = [_parse_item(it, year, shtm, deta) for it in items]
    return {
        "total": _total_count(soup),
        "page_count": len(classes),
        "classes": [asdict(c) for c in classes],
    }

