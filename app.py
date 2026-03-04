import streamlit as st
import pandas as pd
from io import BytesIO

import requests
import pandas as pd
import time
from typing import Dict, Optional, List

# ====== ЛОГИКА CHECKO (всё в одном файле) ======

BASE_CHECKO_KEYS: List[str] = [
    "PHnswhEvix38X4oB",
    "PyzUlgAYPlcR8S5R",
    "HsIErzx4bto4ky1K",
    "Ju2nShbZY6kGrQR9",
    "2LrxVV806yEAXUx0",
    "5A8fAaOMScT3MrTf",
]

class CheckoAPI:
    def __init__(self, api_keys: List[str]):
        if not api_keys:
            raise ValueError("Нужен хотя бы один API ключ Checko")
        self.api_keys = api_keys
        self.current_index = 0
        self.base_url = "https://api.checko.ru/v2"
        self.exhausted = False

    @property
    def api_key(self) -> str:
        return self.api_keys[self.current_index]

    def _switch_key(self) -> bool:
        if self.current_index < len(self.api_keys) - 1:
            self.current_index += 1
            print(f"  → Переключаюсь на следующий API‑ключ (#{self.current_index+1})")
            return True
        self.exhausted = True
        print("  ❌ Ключи закончились окончательно")
        return False

    def _is_limit_message(self, data: dict) -> bool:
        msg = (data.get("message") or "").lower()
        bad_words = ["лимит", "законч", "превышен", "quota", "недостаточно", "исчерпан", "баланс"]
        return any(w in msg for w in bad_words)

    def _request(self, endpoint: str, params: Dict) -> Optional[Dict]:
        while True:
            if self.exhausted:
                return None

            url = f"{self.base_url}/{endpoint}"
            all_params = {"key": self.api_key}
            all_params.update(params)

            try:
                r = requests.get(url, params=all_params, timeout=10)
                data = None
                try:
                    data = r.json()
                except Exception:
                    data = None

                if r.status_code == 429:
                    print("  ⚠️ Лимит по текущему ключу (HTTP 429)")
                    if not self._switch_key():
                        return None
                    continue

                if r.status_code == 403:
                    print("  ⚠️ 403 Forbidden — ключ недействителен/исчерпан")
                    if not self._switch_key():
                        return None
                    continue

                if 400 <= r.status_code < 600:
                    print(f"  ❌ HTTP {r.status_code} ({endpoint})")
                    if not self._switch_key():
                        return None
                    continue

                if isinstance(data, dict):
                    succ = data.get("success")
                    status = data.get("status")
                    if (succ == 0 or status == "error"):
                        if self._is_limit_message(data):
                            print(f"  ⚠️ Лимит/баланс по ключу: {data.get('message')}")
                            if not self._switch_key():
                                return None
                            continue
                        else:
                            print(f"  ❌ Ошибка API (не лимит): {data.get('message')}")
                            return None

                return data

            except requests.exceptions.RequestException as e:
                print(f"  ❌ Ошибка сети/таймаут ({endpoint}) с ключом #{self.current_index+1}: {e}")
                if not self._switch_key():
                    return None
                continue

    def get_company_info(self, inn: str) -> Optional[Dict]:
        return self._request("company", {"inn": inn})

    def get_finances(self, inn: str) -> Optional[Dict]:
        return self._request("finances", {"inn": inn})


def clean_inn(raw_inn: str) -> str:
    if pd.isna(raw_inn):
        return ""
    return str(raw_inn).strip().lstrip("'").strip()

def extract_director_info(company_data: Dict) -> tuple:
    try:
        directors = company_data.get("data", {}).get("Руковод", [])
        if directors:
            d = directors[0]
            return d.get("ФИО", "Нет данных"), d.get("ИНН", "Нет данных")
        return "Нет данных", "Нет данных"
    except Exception:
        return "Ошибка", "Ошибка"

def extract_ogrn(company_data: Dict) -> Optional[str]:
    try:
        return company_data.get("data", {}).get("ОГРН")
    except Exception:
        return None

def extract_website(company_data: Dict) -> str:
    try:
        contacts = company_data.get("data", {}).get("Контакты", {})
        site = contacts.get("ВебСайт")
        return site.strip() if site else "Нет данных"
    except Exception:
        return "Нет данных"

def extract_full_legal_name(company_data: Dict) -> str:
    try:
        data = company_data.get("data", {})
        opf = data.get("ОргПравФорма", {}) or {}
        opf_short = (opf.get("НаимСокр") or opf.get("НаимПолн") or "").strip()
        full_name = (data.get("НаимПолн") or data.get("НаимСокр") or "").strip()

        if not full_name and not opf_short:
            return "Нет данных"

        if opf_short and full_name.upper().startswith(opf_short.upper()):
            normalized_full = full_name[len(opf_short):].strip(" «»\"")
        else:
            normalized_full = full_name

        if normalized_full:
            normalized_full = normalized_full.strip(' "«»')
            name_quoted = f"\"{normalized_full}\""
        else:
            name_quoted = ""

        if opf_short and name_quoted:
            return f"{opf_short} {name_quoted}"
        elif name_quoted:
            return name_quoted
        else:
            return opf_short or "Нет данных"
    except Exception:
        return "Нет данных"

def is_liquidated(company_data: Dict) -> bool:
    try:
        status = (company_data.get("data", {}).get("Статус") or "").strip().lower()
        if not status:
            return False
        return "не действует" in status or "ликвид" in status or "прекращ" in status
    except Exception:
        return False

def get_latest_two_years(finance_data: Dict):
    try:
        years_dict = finance_data.get("data", {})
        years = [y for y in years_dict.keys() if y.isdigit()]
        if not years:
            return None, None
        years_sorted = sorted(years, key=int)
        last_year = years_sorted[-1]
        prev_year = years_sorted[-2] if len(years_sorted) > 1 else None
        return last_year, prev_year
    except Exception:
        return None, None

def extract_financial_for_year(finance_data: Dict, year: str):
    try:
        year_data = finance_data.get("data", {}).get(year, {})
        if not year_data:
            return None, None
        return year_data.get("2110"), year_data.get("2400")
    except Exception:
        return None, None

def to_mln(v):
    if v is None or v == "Нет данных":
        return None
    try:
        return round(float(v) / 1_000_000, 1)
    except Exception:
        return None

def growth(cur, prev):
    if cur is None or prev is None or cur == "Нет данных" or prev == "Нет данных":
        return None
    try:
        c = float(cur)
        p = float(prev)
        if p == 0:
            return None
        return round((c - p) / p * 100, 1)
    except Exception:
        return None

def margin(profit, revenue):
    if profit is None or revenue is None or profit == "Нет данных" or revenue == "Нет данных":
        return None
    try:
        p = float(profit)
        r = float(revenue)
        if r == 0:
            return None
        return round(p / r * 100, 1)
    except Exception:
        return None

def checko_link(ogrn, inn):
    if ogrn:
        return f"https://checko.ru/search?query={ogrn}"
    return f"https://checko.ru/search?query={inn}"

def summary_text(rev_mln, rev_growth, prof_growth, last_year, ogrn, inn):
    parts = []
    if rev_mln is not None and rev_growth is not None:
        s = "+" if rev_growth >= 0 else ""
        parts.append(f"Выручка {s}{rev_growth:.0f}% до {rev_mln} млн")
    elif rev_mln is not None:
        parts.append(f"Выручка {rev_mln} млн")
    else:
        parts.append("Выручка: нет данных")

    if prof_growth is not None:
        s = "+" if prof_growth >= 0 else ""
        parts.append(f"прибыль {s}{prof_growth:.0f}%")
    else:
        parts.append("прибыль: нет данных")

    if last_year:
        parts.append(f"год {last_year}")

    return f"{', '.join(parts)} | {checko_link(ogrn, inn)}"


def process_companies_df(df_input: pd.DataFrame, api_keys: List[str], start_row: int = 0) -> pd.DataFrame:
    required_cols = ["name", "site", "url", "inn", "legal_name"]
    for col in required_cols:
        if col not in df_input.columns:
            raise ValueError(f"Нет колонки '{col}' во входном DataFrame")

    api = CheckoAPI(api_keys)
    rows = []
    total = len(df_input)

    print(f"Компаний в таблице: {total}")
    print(f"Начинаем с строки #{start_row+1}\n")

    for i in range(start_row, total):
        row = df_input.iloc[i]

        if api.exhausted:
            print(f"\n❌ Ключи закончились. Остановились на строке #{i+1} / {row['name']}")
            break

        src_name = str(row["name"])
        src_site = row["site"] if not pd.isna(row["site"]) else ""
        src_url = row["url"] if not pd.isna(row["url"]) else ""
        src_legal_name = row["legal_name"] if not pd.isna(row["legal_name"]) else ""

        inn_raw = row["inn"]
        inn = clean_inn(inn_raw)

        print(f"[{i+1}/{total}] {src_name} (ИНН {inn})")

        if not inn:
            print("  ✗ нет ИНН — пропускаем\n")
            continue

        comp = api.get_company_info(inn)
        time.sleep(0.4)
        if api.exhausted:
            print(f"\n❌ Ключи закончились на company. Строка #{i+1} / {src_name}")
            break

        fins = api.get_finances(inn)
        time.sleep(0.4)
        if api.exhausted:
            print(f"\n❌ Ключи закончились на finances. Строка #{i+1} / {src_name}")
            break

        if comp and is_liquidated(comp):
            print("  ✗ ликвидирована/не действует — пропускаем\n")
            continue

        if fins:
            last_year, prev_year = get_latest_two_years(fins)
        else:
            last_year = prev_year = None

        if not last_year:
            print("  ✗ нет данных по последнему году — пропускаем\n")
            continue

        rev_last = prof_last = rev_prev = None
        if fins:
            rev_last, prof_last = extract_financial_for_year(fins, last_year)
            if prev_year:
                rev_prev, _ = extract_financial_for_year(fins, prev_year)

        rev_last_mln = to_mln(rev_last)
        prof_last_mln = to_mln(prof_last)
        rev_growth = growth(rev_last, rev_prev)
        marg = margin(prof_last, rev_last)

        if comp:
            director_fio, director_inn = extract_director_info(comp)
            ogrn = extract_ogrn(comp)
            site_checko = extract_website(comp)
            full_legal_name = extract_full_legal_name(comp)
        else:
            director_fio = director_inn = "Нет данных"
            ogrn = None
            site_checko = "Нет данных"
            full_legal_name = "Нет данных"

        prof_growth = growth(prof_last, rev_prev)
        dyn = summary_text(rev_last_mln, rev_growth, prof_growth, last_year, ogrn, inn)

        rows.append({
            "name": src_name,
            "site (исходный)": src_site,
            "url": src_url,
            "inn (сырой из файла)": inn_raw,
            "inn": inn,
            "legal_name (исходный)": src_legal_name,
            "Юрлицо (полное)": full_legal_name,
            "ФИО руководителя": director_fio,
            "ИНН руководителя": director_inn,
            "Сайт (Checko)": site_checko,
            "Год (последний)": last_year,
            "Год (предыдущий)": prev_year if prev_year else "Нет данных",
            "Выручка (последний год), млн руб.": rev_last_mln if rev_last_mln is not None else "Нет данных",
            "Чистая прибыль (последний год), млн руб.": prof_last_mln if prof_last_mln is not None else "Нет данных",
            "Рост выручки (последний/предыдущий), %": rev_growth if rev_growth is not None else "Нет данных",
            "Маржинальность (последний год), %": marg if marg is not None else "Нет данных",
            "Динамика": dyn
        })

        print("  ✓ прошло\n")

    return pd.DataFrame(rows)

st.set_page_config(page_title="Checko Enricher", page_icon="📊", layout="wide")
st.title("Обогащение таблицы через Checko")

st.markdown(
    "Загрузи CSV/Excel с колонками **name, site, url, inn, legal_name** — в ответ получишь таблицу с юрлицом, директором, финансами."
)

# Ввод дополнительных ключей (опционально)
extra_keys_text = st.text_area(
    "Дополнительные API‑ключи Checko (по одному в строке, опционально)",
    value="",
    height=100
)

uploaded_file = st.file_uploader(
    "Загрузить входной файл (CSV или Excel)",
    type=["csv", "xlsx", "xls"]
)

start_row = st.number_input(
    "Начать с строки (0‑индекс, для продолжения с середины)",
    min_value=0,
    value=0,
    step=1
)

if uploaded_file is not None:
    # читаем вход
    if uploaded_file.name.lower().endswith(".csv"):
        df_input = pd.read_csv(uploaded_file)
    else:
        df_input = pd.read_excel(uploaded_file)

    st.subheader("Входные данные (первые строки)")
    st.dataframe(df_input.head())

    if st.button("Запустить обработку"):
        # собираем ключи
        extra_keys = [line.strip() for line in extra_keys_text.splitlines() if line.strip()]
        api_keys = BASE_CHECKO_KEYS + extra_keys
        api_keys = [k for k in api_keys if k]

        if not api_keys:
            st.error("Ни одного API‑ключа не указано.")
        else:
            with st.spinner("Обрабатываем компании..."):
                result_df = process_companies_df(df_input, api_keys=api_keys, start_row=start_row)

            st.success(f"Готово! Получено строк: {len(result_df)}")

            st.subheader("Результат (первые строки)")
            st.dataframe(result_df.head())

            buffer = BytesIO()
            result_df.to_csv(buffer, index=False, encoding="utf-8-sig")
            buffer.seek(0)

            st.download_button(
                label="Скачать результат (CSV)",
                data=buffer,
                file_name="result_checko.csv",
                mime="text/csv"
            )
