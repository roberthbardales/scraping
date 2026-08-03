import argparse
import base64
import html
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

API_URL = os.getenv("CVM_API_URL", "https://api.getinjob.app/")
EMAIL = os.getenv("CVM_EMAIL")
PASSWORD = os.getenv("CVM_PASSWORD")
CLIENT_KEY = os.getenv("CVM_CLIENT_KEY", "UnN3YUFWNHRpZzY5bEhzenV1YjRQQzRnTkpVdTF0")
CLIENT_VERSION = os.getenv("CVM_CLIENT_VERSION", "1.0.0")
PLATFORM = os.getenv("CVM_PLATFORM", "cvmatcher")

HTML_FILE = BASE_DIR / "ofertas.html"
FILTERS_FILE = BASE_DIR / "filtros.json"
PAGE_SIZE = 25
TIMEOUT = 70
MAX_RETRIES = 6
RETRY_WAIT = 2

BROWSER_HEADERS = {
    "Origin": "https://dashboard.cvmatcher.app",
    "Referer": "https://dashboard.cvmatcher.app/",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
}

# timeFilter ids -> from_age en la API
TIME_FILTERS = {
    "1": 1,
    "3": 3,
    "7": 7,
    "14": 14,
    "30": 30,
}

DEFAULT_FILTERS = {
    "search": ["python", "hacking", "django"],
    "country_id": 1,
    "from_age": 3,
    "type_order": 1,
    "job_category_id": [3],
    "job_seniority": [2, 1, 4],
}


def client_data_header():
    now = datetime.now(ZoneInfo("America/Lima"))
    formatted = f"{now.month}/{now.day}/{now.year}, {now.strftime('%I:%M:%S %p')}"
    return base64.b64encode(formatted.encode()).decode()


def build_headers(token=None, extra=None):
    headers = {
        "x-client-data": client_data_header(),
        "x-client-key": CLIENT_KEY,
        "x-client-version": CLIENT_VERSION,
        "x-platform": PLATFORM,
        "Content-Type": "application/json",
        **BROWSER_HEADERS,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra:
        headers.update(extra)
    return headers


def login(session):
    if not EMAIL or not PASSWORD:
        sys.exit("Falta CVM_EMAIL o CVM_PASSWORD en el archivo .env")
    resp = session.post(
        f"{API_URL}auth/login/",
        json={"email": EMAIL, "password": PASSWORD},
        headers=build_headers(),
        timeout=30,
    )
    if resp.status_code != 200:
        sys.exit(
            f"Login fallido ({resp.status_code}). Respuesta:\n{resp.text[:500]}"
        )
    data = resp.json()
    token = data.get("token")
    if token:
        session.cookies.set("token", token, path="/")
    return data, token


def load_filters():
    if FILTERS_FILE.exists():
        try:
            loaded = json.loads(FILTERS_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                merged = DEFAULT_FILTERS.copy()
                merged.update(loaded)
                return merged
            return DEFAULT_FILTERS.copy()
        except (ValueError, OSError):
            return DEFAULT_FILTERS.copy()
    return DEFAULT_FILTERS.copy()


def keyword_slug(keyword):
    return re.sub(r"[^a-z0-9-]+", "-", (keyword or "").lower()).strip("-") or "todas"


def build_filter_body(filters, keyword=None):
    body = {}
    if keyword is not None:
        body["job"] = [keyword]
    elif filters.get("search"):
        body["job"] = filters["search"] if isinstance(filters["search"], list) else [filters["search"]]
    if filters.get("location"):
        body["location"] = filters["location"]
    if filters.get("country_id"):
        body["country_id"] = int(filters["country_id"])
    if filters.get("from_age"):
        body["from_age"] = int(filters["from_age"])
    if filters.get("type_order"):
        body["type_order"] = int(filters["type_order"])
    if filters.get("job_category_id"):
        body["job_category_id"] = [int(x) for x in filters["job_category_id"]]
    if filters.get("job_seniority"):
        body["job_seniority"] = [int(x) for x in filters["job_seniority"]]
    if filters.get("work_modality_id"):
        body["work_modality_id"] = [int(x) for x in filters["work_modality_id"]]
    if filters.get("job_type_id"):
        body["job_type_id"] = [int(x) for x in filters["job_type_id"]]
    if filters.get("salary_min"):
        body["salary_min"] = int(filters["salary_min"])
    if filters.get("salary_max"):
        body["salary_max"] = int(filters["salary_max"])
    if filters.get("currency_type"):
        body["currency_type"] = filters["currency_type"]
    if filters.get("p_english_req") is not None:
        body["p_english_req"] = bool(filters["p_english_req"])
    return body


def post_jobs_page(session, token, page, body):
    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = session.post(
                f"{API_URL}jobs/search",
                params={"page": page, "size": PAGE_SIZE, "with_match": "true"},
                json=body,
                headers=build_headers(token=token),
                timeout=TIMEOUT,
            )
            if resp.status_code in (200, 201):
                try:
                    return resp.json()
                except ValueError:
                    last_error = f"respuesta no JSON: {resp.text[:200]}"
            else:
                last_error = f"HTTP {resp.status_code}: {resp.text[:150]}"
        except requests.exceptions.RequestException as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        if attempt < MAX_RETRIES:
            print(f"    pagina {page}: intento {attempt}/{MAX_RETRIES} -> {last_error}")
            time.sleep(RETRY_WAIT)
    raise RuntimeError(f"pagina {page} fallo tras {MAX_RETRIES} intentos: {last_error}")


SOURCE_NAMES = {
    "computrabajo": "Computrabajo",
    "indeed": "Indeed",
    "linkedin": "LinkedIn",
    "bumeran": "Bumeran",
    "workdayjobs": "Workday",
    "myworkdayjobs": "Workday",
    "yondur": "Yondur",
    "supersol": "SuperSol",
    "coppel": "Coppel",
    "jobs": "Portal de empleo",
}


LEVELS = [
    (1, "Practicas", re.compile(r"\bpracticante\b|\btrainee\b|\bpasante\b|\bbecario\b|\bpre[- ]?profesional\b", re.I)),
    (2, "Junior", re.compile(r"\bj[Ãºu]nior\b|\bjr\.?\b|\bjun\.\b", re.I)),
    (3, "Semi Senior", re.compile(r"\bsemi[- ]?(?:senior|s?r)\.?\b|\bssr\.?\b", re.I)),
    (4, "Senior", re.compile(r"\bsenior\b|\bsr\.?\b|\bstaff\b|\blead\b|\bprincipal\b|\barchitect\b|\btech[- ]?lead\b|\bexperto\b", re.I)),
]

BADGE_CLASSES = {
    1: "bg-blue-600",
    2: "bg-emerald-600",
    3: "bg-amber-600",
    4: "bg-red-600",
    5: "bg-gray-500",
}

SOURCE_BADGE_CLASSES = {
    "computrabajo": "bg-sky-100 text-sky-700",
    "indeed": "bg-blue-100 text-blue-700",
    "linkedin": "bg-blue-700 text-white",
    "bumeran": "bg-orange-100 text-orange-700",
    "workday": "bg-violet-100 text-violet-700",
    "oraclecloud": "bg-rose-100 text-rose-700",
}


def source_badge_class(source):
    for key, cls in SOURCE_BADGE_CLASSES.items():
        if key in (source or "").lower():
            return cls
    return "bg-gray-100 text-gray-600"


def detect_level(title):
    for rank, label, pattern in LEVELS:
        if pattern.search(title):
            return rank, label
    return 5, "Sin nivel"


def source_from_url(url):
    try:
        domain = url.split("//", 1)[1].split("/", 1)[0].lower()
    except IndexError:
        return url
    for key, name in SOURCE_NAMES.items():
        if key in domain:
            return name
    parts = domain.replace("www.", "").split(".")
    return parts[0].capitalize() if parts else domain


def jobs_from_response(data):
    jobs = []
    for job in data.get("data", []):
        url = job.get("url")
        if not url:
            continue
        rank, label = detect_level(job.get("title") or "")
        jobs.append(
            {
                "title": job.get("title") or "Sin titulo",
                "company": job.get("company") or "",
                "location": job.get("location") or "",
                "salary_min": job.get("salary_min"),
                "salary_max": job.get("salary_max"),
                "currency_type": job.get("currency_type") or "",
                "posted_date": job.get("posted_date") or "",
                "source": source_from_url(url),
                "logo_url": (
                    job.get("company_logo")
                    or job.get("logo_url")
                    or job.get("logo")
                    or job.get("company_image")
                    or job.get("image")
                    or ""
                ),
                "skills": (job.get("technical_skills") or [])[:8],
                "level_rank": rank,
                "level": label,
                "url": url,
            }
        )
    return jobs


def fetch_jobs(session, token, body, max_pages):
    jobs = {}
    page = 1
    while page <= max_pages:
        try:
            data = post_jobs_page(session, token, page, body)
        except RuntimeError as exc:
            print(f"  Abortando: {exc}")
            break
        page_jobs = jobs_from_response(data)
        before = len(jobs)
        for job in page_jobs:
            jobs[job["url"]] = job
        total = data.get("count") or 0
        print(
            f"  Pagina {page}: {len(jobs) - before} ofertas nuevas "
            f"({total} en total)"
        )
        if len(page_jobs) < PAGE_SIZE or total == 0 or page * PAGE_SIZE >= total:
            break
        page += 1
    return list(jobs.values())


CURRENCY_SYMBOLS = {
    "PEN": "S/.",
    "USD": "US$",
    "": "S/.",
}


def currency_symbol(job):
    return CURRENCY_SYMBOLS.get((job.get("currency_type") or "").upper(), "")


def fmt_amount(value):
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def format_salary(job):
    symbol = currency_symbol(job)
    if job.get("salary_min") and job.get("salary_max"):
        return f"{symbol} {fmt_amount(job['salary_min'])} - {fmt_amount(job['salary_max'])}"
    if job.get("salary_min"):
        return f"{symbol} {fmt_amount(job['salary_min'])}+"
    return ""


def format_date(value):
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%d/%m/%Y")
    except ValueError:
        return value[:10]


def escape(value):
    return html.escape(str(value or ""), quote=True)


def sort_key(job):
    return job.get("posted_date") or ""


def build_rows(jobs):
    rows = []
    ordered = sorted(jobs, key=sort_key, reverse=True)
    ordered = sorted(ordered, key=lambda job: job.get("level_rank", 5))
    for num, job in enumerate(ordered, 1):
        logo = job.get("logo_url") or ""
        company_initial = (job["company"][:1] or "?").upper()
        rows.append(
            "<tr"
            f' data-search="{escape((" ".join(job.get("skills", [])) + " " + job["title"] + " " + job["company"] + " " + job["source"] + " " + job["location"] + " " + job["level"]).lower())}"'
            f' data-web="{escape(job["source"])}"'
            f' data-level="{escape(job["level"])}"'
            f' data-rank="{job["level_rank"]}"'
            f' data-salary="{job.get("salary_min") or 0}"'
            f' data-date="{escape(job["posted_date"])}"'
            ' class="odd:bg-white even:bg-gray-50 hover:bg-indigo-50/60 transition-colors"'
            ">"
            f'<td class="num text-gray-400">{num}</td>'
            f'<td class="company-cell">'
            f'<div class="flex items-center gap-2 min-w-0">'
            f'<div class="w-8 h-8 rounded-full bg-slate-100 border border-slate-200 flex items-center justify-center overflow-hidden shrink-0">'
            + (
                f'<img src="{escape(logo)}" alt="{escape(job["company"])}" class="w-full h-full object-contain bg-white" '
                f'onerror="this.remove(); this.parentElement.innerHTML=\'<span class=&quot;text-[11px] font-bold text-slate-500&quot;>{escape(company_initial)}</span>\';">'
                if logo
                else f'<span class="text-[11px] font-bold text-slate-500">{escape(company_initial)}</span>'
            )
            + '</div>'
            f'<div class="min-w-0">'
            f'<div class="font-medium text-slate-800 truncate">{escape(job["company"])}</div>'
            f'</div>'
            f'</div>'
            f'</td>'
            f'<td><span class="inline-block px-2 py-0.5 rounded-full text-[11px] font-medium {source_badge_class(job["source"])}">{escape(job["source"])}</span></td>'
            f'<td><span class="inline-block px-2 py-0.5 rounded-full text-[11px] font-semibold text-white whitespace-nowrap shadow-sm {BADGE_CLASSES[job["level_rank"]]}">{escape(job["level"])}</span></td>'
            f"<td>{escape(job['location'])}</td>"
            f'<td class="date whitespace-nowrap text-gray-500">{escape(format_date(job["posted_date"]))}</td>'
            f'<td class="title max-w-[380px]"><a href="{escape(job["url"])}" target="_blank" '
            f'rel="noopener" class="text-blue-700 hover:text-indigo-600 font-medium hover:underline">{escape(job["title"])}</a></td>'
            "</tr>"
        )
    return "".join(rows)


def build_filter_pills(filters, keyword):
    pills = [
        f'<span class="bg-indigo-600 text-white text-xs font-semibold px-3 py-1 rounded-full">{escape(keyword)}</span>'
    ]
    for k, v in sorted(filters.items()):
        if k == "search":
            continue
        pills.append(
            f'<span class="bg-indigo-100 text-indigo-800 text-xs font-medium px-3 py-1 rounded-full">{escape(str(k))}: {escape(str(v))}</span>'
        )
    return "".join(pills)


THEAD = """<tr>
          <th data-key="#" class="w-8">#</th>
          <th data-sort="text" data-key="Empresa">Empresa <span class="arrow text-[10px] opacity-60 ml-0.5"></span></th>
          <th data-sort="web" data-key="Web">Web <span class="arrow text-[10px] opacity-60 ml-0.5"></span></th>
          <th data-sort="rank" data-key="Nivel">Nivel <span class="arrow text-[10px] opacity-60 ml-0.5"></span></th>
          <th data-sort="text" data-key="Ubicaci&oacute;n" class="max-sm:hidden">Ubicaci&oacute;n <span class="arrow text-[10px] opacity-60 ml-0.5"></span></th>
          <th data-sort="date" data-key="Publicado">Publicado <span class="arrow text-[10px] opacity-60 ml-0.5"></span></th>
          <th data-sort="text" data-key="Oferta">Oferta <span class="arrow text-[10px] opacity-60 ml-0.5"></span></th>
        </tr>"""


def build_panel(keyword, prefix, jobs, filters):
    return f"""  <div id="tab-{prefix}" class="tab-panel hidden">
    <div class="flex flex-wrap items-center gap-2 mb-4">
      <span class="text-sm font-semibold text-gray-500 mr-1">Filtros:</span>
      {build_filter_pills(filters, keyword)}
    </div>
    <div class="bg-white rounded-2xl border border-gray-200 shadow-sm p-4 mb-5">
      <div class="flex flex-wrap gap-2.5">
        <div class="relative flex-1 min-w-[220px]">
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-gray-400 pointer-events-none"><path fill-rule="evenodd" d="M9 3.5a5.5 5.5 0 100 11 5.5 5.5 0 000-11zM2 9a7 7 0 1112.452 4.391l3.328 3.329a.75.75 0 11-1.06 1.06l-3.329-3.328A7 7 0 012 9z" clip-rule="evenodd"/></svg>
          <input id="q-{prefix}" type="search" placeholder="Buscar ofertas, empresas, skills..." class="w-full pl-9 pr-3 py-2.5 border border-gray-300 rounded-xl text-sm bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/40 focus:border-indigo-500">
        </div>
        <select id="f-web-{prefix}" class="px-3 py-2.5 border border-gray-300 rounded-xl text-sm bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/40 focus:border-indigo-500"><option value="">Todas las webs</option></select>
        <select id="f-level-{prefix}" class="px-3 py-2.5 border border-gray-300 rounded-xl text-sm bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/40 focus:border-indigo-500"><option value="">Todos los niveles</option></select>
        <select id="f-days-{prefix}" class="px-3 py-2.5 border border-gray-300 rounded-xl text-sm bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/40 focus:border-indigo-500">
          <option value="">Todas las fechas</option>
          <option value="0">Hoy</option>
          <option value="1">Ayer</option>
          <option value="2">Anteayer</option>
        </select>
        <button onclick="resetFilters{prefix}()" class="px-4 py-2.5 bg-slate-900 text-white rounded-xl text-sm font-medium cursor-pointer hover:bg-slate-700 transition-colors">Limpiar</button>
      </div>
      <div class="mt-3 flex items-center gap-2">
        <span id="count-{prefix}" class="inline-block bg-slate-900 text-white text-xs font-semibold px-3 py-1 rounded-full"></span>
      </div>
    </div>
    <div class="bg-white rounded-2xl border border-gray-200 shadow-sm overflow-x-auto">
      <table class="w-full border-collapse min-w-[760px] [&_td]:px-2.5 [&_td]:py-1.5 [&_td]:text-[13px] [&_td]:border-b [&_td]:border-gray-100 [&_td]:align-top">
        <thead class="bg-slate-900 text-slate-100 [&_th]:px-2.5 [&_th]:py-1.5 [&_th]:text-left [&_th]:text-[11px] [&_th]:uppercase [&_th]:tracking-wider [&_th]:font-semibold [&_th]:whitespace-nowrap [&_th]:cursor-pointer [&_th]:select-none [&_th:hover]:bg-slate-800 [&_th]:transition-colors">
          {THEAD}
        </thead>
        <tbody id="tbody-{prefix}">
          {build_rows(jobs)}
        </tbody>
      </table>
      <div id="empty-{prefix}" class="hidden text-center py-16 px-6">
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor" class="w-10 h-10 mx-auto text-gray-300 mb-3"><path fill-rule="evenodd" d="M8 4a4 4 0 100 8 4 4 0 000-8zM2 8a6 6 0 1110.89 3.476l4.817 4.817a1 1 0 01-1.414 1.414l-4.816-4.816A6 6 0 012 8z" clip-rule="evenodd"/></svg>
        <p class="text-lg font-semibold text-gray-600">Sin resultados</p>
        <p class="text-sm text-gray-400 mt-1">Ajusta la b&uacute;squeda o los filtros para ver ofertas.</p>
      </div>
    </div>
  </div>"""


def build_panel_script(prefix):
    return f"""
(function () {{
  var tbody = document.getElementById('tbody-{prefix}');
  var table = tbody.closest('table');
  var rows = Array.prototype.slice.call(tbody.querySelectorAll('tr'));
  var qEl = document.getElementById('q-{prefix}');
  var webSel = document.getElementById('f-web-{prefix}');
  var levelSel = document.getElementById('f-level-{prefix}');
  var daysSel = document.getElementById('f-days-{prefix}');
  var countEl = document.getElementById('count-{prefix}');
  var emptyEl = document.getElementById('empty-{prefix}');
  var webs = {{}}, levels = {{}};
  rows.forEach(function (r) {{
    webs[r.dataset.web] = 1;
    levels[r.dataset.level] = 1;
  }});
  Object.keys(webs).sort().forEach(function (w) {{
    var o = document.createElement('option');
    o.value = w; o.textContent = w;
    webSel.appendChild(o);
  }});
  var order = ['Practicas', 'Junior', 'Semi Senior', 'Senior', 'Sin nivel'];
  Object.keys(levels).sort(function (a, b) {{
    return order.indexOf(a) - order.indexOf(b);
  }}).forEach(function (l) {{
    var o = document.createElement('option');
    o.value = l; o.textContent = l;
    levelSel.appendChild(o);
  }});
  function apply() {{
    var q = (qEl.value || '').toLowerCase().trim();
    var w = webSel.value, lv = levelSel.value;
    var days = daysSel.value === '' ? null : parseInt(daysSel.value, 10);
    var today = new Date();
    var todayKey = today.toISOString().slice(0, 10);
    var shown = 0;
    rows.forEach(function (r) {{
      var rowDateKey = r.dataset.date ? r.dataset.date.slice(0, 10) : '';
      var dateOk = true;
      if (days !== null) {{
        var target = new Date(today);
        target.setDate(target.getDate() - days);
        var targetKey = target.toISOString().slice(0, 10);
        dateOk = rowDateKey === targetKey;
      }}
      var ok = (!q || r.dataset.search.indexOf(q) !== -1) &&
               (!w || r.dataset.web === w) &&
               (!lv || r.dataset.level === lv) &&
               dateOk;
      r.style.display = ok ? '' : 'none';
      if (ok) {{
        shown++;
        r.querySelector('td.num').textContent = shown;
      }}
    }});
    countEl.textContent = shown === rows.length
      ? rows.length + ' ofertas'
      : 'Mostrando ' + shown + ' de ' + rows.length + ' ofertas';
    emptyEl.classList.toggle('hidden', shown !== 0);
  }}
  window['applyFilters{prefix}'] = apply;
  qEl.addEventListener('input', apply);
  webSel.addEventListener('change', apply);
  levelSel.addEventListener('change', apply);
  daysSel.addEventListener('change', apply);
  window['resetFilters{prefix}'] = function () {{
    qEl.value = ''; webSel.value = ''; levelSel.value = ''; daysSel.value = '';
    apply();
  }};
  var sortDir = {{}};
  table.querySelectorAll('th[data-sort]').forEach(function (th) {{
    th.addEventListener('click', function () {{
      var kind = th.dataset.sort;
      var key = th.dataset.key;
      sortDir[key] = sortDir[key] === 'asc' ? 'desc' : 'asc';
      var dir = sortDir[key];
      table.querySelectorAll('th .arrow').forEach(function (a) {{ a.textContent = ''; }});
      th.querySelector('.arrow').textContent = dir === 'asc' ? '\\u25b2' : '\\u25bc';
      rows.sort(function (a, b) {{
        var va, vb;
        if (kind === 'rank') {{ va = +a.dataset.rank; vb = +b.dataset.rank; }}
        else if (kind === 'salary') {{ va = +a.dataset.salary; vb = +b.dataset.salary; }}
        else if (kind === 'date') {{ va = a.dataset.date; vb = b.dataset.date; }}
        else if (kind === 'web') {{ va = a.dataset.web; vb = b.dataset.web; }}
        else {{
          va = (a.cells[th.cellIndex] ? a.cells[th.cellIndex].textContent : '').toLowerCase();
          vb = (b.cells[th.cellIndex] ? b.cells[th.cellIndex].textContent : '').toLowerCase();
        }}
        var cmp = va < vb ? -1 : va > vb ? 1 : 0;
        return dir === 'asc' ? cmp : -cmp;
      }});
      rows.forEach(function (r) {{ tbody.appendChild(r); }});
      apply();
    }});
  }});
  apply();
}})();
"""


def build_html(searches, filters):
    generated = datetime.now(ZoneInfo("America/Lima")).strftime(
        "%d/%m/%Y %H:%M:%S"
    )
    total = sum(len(s["jobs"]) for s in searches)
    tabs = []
    panels = []
    scripts = []
    for i, s in enumerate(searches):
        keyword = s["keyword"]
        prefix = keyword_slug(keyword)
        first = i == 0
        tabs.append(
            f'<button data-tab="{prefix}" onclick="showTab(\'{prefix}\')" '
            f'class="tab-btn px-4 py-2 rounded-xl text-sm font-semibold border transition-colors '
            + (
                "bg-slate-900 text-white border-slate-900 shadow-sm"
                if first
                else "bg-white text-gray-600 border-gray-300 hover:bg-gray-50"
            )
            + f'">{escape(keyword)}'
            f'<span class="tab-count inline-block ml-2 text-xs font-bold px-2 py-0.5 rounded-full '
            + ("bg-white/20 text-white" if first else "bg-slate-100 text-slate-600")
            + f'">{len(s["jobs"])}</span></button>'
        )
        panels.append(build_panel(keyword, prefix, s["jobs"], filters))
        scripts.append(build_panel_script(prefix))
    panels_html = "".join(panels)
    tabs_html = "".join(tabs)
    scripts_html = "".join(scripts)
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Ofertas de trabajo</title>
<script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-[#f1f3f6] text-[#1f2933] font-sans">
<div class="max-w-[1200px] mx-auto p-4 sm:p-6">
  <div class="flex flex-wrap gap-2 mb-6">
    {tabs_html}
  </div>

  {panels_html}

  <footer class="mt-6 text-center text-xs text-gray-400">
    Generado autom&aacute;ticamente por scraper.py &middot; {generated}
  </footer>
</div>
<script>
function showTab(name) {{
  document.querySelectorAll('.tab-btn').forEach(function (b) {{
    if (b.dataset.tab === name) {{
      b.classList.add('bg-slate-900', 'text-white', 'border-slate-900', 'shadow-sm');
      b.classList.remove('bg-white', 'text-gray-600', 'border-gray-300', 'hover:bg-gray-50');
      b.querySelector('.tab-count').classList.replace('bg-slate-100', 'bg-white/20');
      b.querySelector('.tab-count').classList.replace('text-slate-600', 'text-white');
    }} else {{
      b.classList.remove('bg-slate-900', 'text-white', 'border-slate-900', 'shadow-sm');
      b.classList.add('bg-white', 'text-gray-600', 'border-gray-300', 'hover:bg-gray-50');
      b.querySelector('.tab-count').classList.replace('bg-white/20', 'bg-slate-100');
      b.querySelector('.tab-count').classList.replace('text-white', 'text-slate-600');
    }}
  }});
  document.querySelectorAll('.tab-panel').forEach(function (p) {{
    p.classList.toggle('hidden', p.id !== 'tab-' + name);
  }});
}}
{scripts_html}
</script>
</body>
</html>
"""



def save_results(searches, filters):
    HTML_FILE.write_text(build_html(searches, filters), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Scraper de ofertas CVMATCHER")
    parser.add_argument("--search", nargs="*", help="Palabras clave (ej: python)")
    parser.add_argument("--country", type=int, help="country_id (1 = Peru)")
    parser.add_argument("--days", type=int, help="Dias: 1, 3, 7, 14, 30 (from_age)")
    parser.add_argument("--order", type=int, help="type_order (1 = relevancia)")
    parser.add_argument("--location", help="Ubicacion (ej: Lima)")
    parser.add_argument("--modality", type=int, action="append", help="work_modality_id")
    parser.add_argument("--seniority", type=int, action="append", help="job_seniority")
    parser.add_argument("--job-type", type=int, action="append", help="job_type_id")
    parser.add_argument("--salary-min", type=int)
    parser.add_argument("--salary-max", type=int)
    parser.add_argument("--english", action="store_true", help="p_english_req=true")
    parser.add_argument(
        "--max-pages",
        type=int,
        default=2000,
        help="Maximo de paginas a recorrer (default 2000)",
    )
    args = parser.parse_args()

    filters = load_filters()
    if args.search:
        filters["search"] = args.search
    if args.country is not None:
        filters["country_id"] = args.country
    if args.days is not None:
        filters["from_age"] = args.days
    if args.order is not None:
        filters["type_order"] = args.order
    if args.location:
        filters["location"] = args.location
    if args.modality:
        filters["work_modality_id"] = args.modality
    if args.seniority:
        filters["job_seniority"] = args.seniority
    if args.job_type:
        filters["job_type_id"] = args.job_type
    if args.salary_min is not None:
        filters["salary_min"] = args.salary_min
    if args.salary_max is not None:
        filters["salary_max"] = args.salary_max
    if args.english:
        filters["p_english_req"] = True

    keywords = filters.get("search") or [""]
    print(f"Backend: {API_URL}")
    print(f"Busquedas: {keywords}")

    session = requests.Session()
    _, token = login(session)
    print("Login OK")

    searches = []
    for keyword in keywords:
        body = build_filter_body(filters, keyword)
        print(f"\nBuscando '{keyword}' ...")
        print(f"Filtros: {json.dumps(body, ensure_ascii=False)}")
        jobs = fetch_jobs(session, token, body, args.max_pages)
        searches.append(
            {
                "keyword": keyword,
                "jobs": jobs,
            }
        )
        print(f"Total '{keyword}': {len(jobs)} ofertas")

    save_results(searches, filters)
    print(
        f"\nGuardado: ofertas.html (pestanas: {', '.join(s['keyword'] for s in searches)})"
    )


if __name__ == "__main__":
    main()
