import datetime
import re
from typing import Any, Dict, List, Tuple
import pandas as pd
import streamlit as st


def format_cell_value(val: Any) -> str:
    """セル値を表示用文字列に変換する"""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    if isinstance(val, (pd.Timestamp, datetime.datetime, datetime.date)):
        if isinstance(val, datetime.datetime) and val.hour == 0 and val.minute == 0 and val.second == 0:
            return f"{val.year}/{val.month}/{val.day}"
        return str(val)
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def cell_to_md(val: Any) -> str:
    """セル値をMarkdownテーブルのセル文字列に変換する（改行は<br>、パイプはエスケープ）"""
    text = format_cell_value(val)
    text = text.replace("|", "\\|")
    text = text.replace("\r\n", "<br>").replace("\n", "<br>")
    return text


def lines_to_md_bullets(text: str) -> str:
    """改行区切りテキストをMarkdownの箇条書き（- ...）に変換する（2スペースインデント対応）"""
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return "- なし"

    out: List[str] = []
    for raw in lines:
        stripped_leading = raw.lstrip(" \t\u3000")
        is_indented = (len(raw) - len(stripped_leading)) >= 2 or raw.startswith(("  ", "\t", "\u3000"))
        content = stripped_leading.lstrip("-・* ")
        if is_indented:
            out.append(f"  - {content}")
        else:
            out.append(f"- {content}")
    return "\n".join(out)


def render_md_table(headers: List[str], rows: List[List[Any]], left_align: bool = True) -> str:
    """Markdown形式のテーブル文字列を生成する"""
    if not headers:
        return ""
    header_line = "|" + "|".join(cell_to_md(h) for h in headers) + "|"
    sep_cell = ":----" if left_align else "-----"
    sep_line = "|" + "|".join(sep_cell for _ in headers) + "|"
    body_lines = [
        "|" + "|".join(cell_to_md(c) for c in row) + "|"
        for row in rows
    ]
    return "\n".join([header_line, sep_line] + body_lines)


def _extract_section_texts(row_list: List[List[Any]], start_idx: int) -> Dict[str, str]:
    """行リストの途中から現れる「■対応状況」「■今週作業」「■残課題」「■今後のスケジュール」ブロックを抽出する"""
    sections: Dict[str, str] = {}
    current_key = ""
    buf: List[str] = []

    for r in row_list[start_idx:]:
        non_empty = [format_cell_value(v) for v in r if format_cell_value(v) != ""]
        if not non_empty:
            continue
        first = non_empty[0]
        if first in ("■対応状況", "■今週作業", "■残課題", "■今後のスケジュール"):
            if current_key:
                sections[current_key] = "\n".join(buf)
            current_key = first
            buf = []
        elif current_key:
            buf.append(" ".join(non_empty))

    if current_key:
        sections[current_key] = "\n".join(buf)
    return sections


def parse_sogo_sheet(df_raw: pd.DataFrame) -> Dict[str, Any]:
    """
    新フォーマットの「総合試験」シートを解析する。
    1シート内に ▼パッケージ系 と ▼システム系（または2つ目の ▼...系）テーブル、
    さらに下部に ■今週作業・■残課題 が含まれる構成に対応。
    """
    df = df_raw.dropna(how="all").dropna(axis=1, how="all").copy()
    result: Dict[str, Any] = {
        "pkg": ([], [], ""),
        "sys": ([], [], ""),
        "next_work": "",
        "issues": "",
    }
    if df.empty:
        return result

    row_list = [list(r) for _, r in df.iterrows()]
    tables: List[Tuple[str, List[str], List[List[Any]], str]] = []

    current_category = ""
    current_summary = ""
    i = 0
    while i < len(row_list):
        vals = [format_cell_value(v) for v in row_list[i]]
        non_empty = [v for v in vals if v]
        if not non_empty:
            i += 1
            continue

        first = non_empty[0]

        if first in ("■今週作業", "■残課題"):
            sec = _extract_section_texts(row_list, i)
            result["next_work"] = sec.get("■今週作業", "")
            result["issues"] = sec.get("■残課題", "")
            break

        if first.startswith("▼"):
            current_category = first
            current_summary = ""
            i += 1
            continue

        if "終了" in first and ("テスト中" in first or "件" in first):
            current_summary = first
            i += 1
            continue

        if "製品名" in vals and ("担当者" in vals or "種類" in vals):
            h_indices = [idx for idx, v in enumerate(vals) if v != ""]
            headers = [vals[idx] for idx in h_indices]
            data_rows: List[List[Any]] = []
            j = i + 1
            while j < len(row_list):
                next_vals = [format_cell_value(v) for v in row_list[j]]
                next_non_empty = [v for v in next_vals if v]
                if not next_non_empty:
                    break
                n_first = next_non_empty[0]
                if n_first.startswith(("▼", "■")) or ("終了" in n_first and "件" in n_first) or ("製品名" in next_vals):
                    break
                data_rows.append([row_list[j][idx] if idx < len(row_list[j]) else "" for idx in h_indices])
                j += 1

            tables.append((current_category, headers, data_rows, current_summary))
            i = j
            continue

        i += 1

    if len(tables) >= 1:
        _, h1, r1, s1 = tables[0]
        result["pkg"] = (h1, r1, s1)
    if len(tables) >= 2:
        _, h2, r2, s2 = tables[1]
        result["sys"] = (h2, r2, s2)

    return result


def parse_kaizen_sheet(df_raw: pd.DataFrame) -> Dict[str, Any]:
    """
    新フォーマットの「改善テスト」シートを解析する。
    進捗一覧・■テスト状況・■完了・■対応状況・■今週作業・■残課題 をすべて抽出する。
    """
    df = df_raw.dropna(how="all").dropna(axis=1, how="all").copy()
    result: Dict[str, Any] = {
        "progress_headers": [],
        "progress_rows": [],
        "test_status_tables": [],
        "completed_tables": [],
        "status": "",
        "next_work": "",
        "issues": "",
    }
    if df.empty:
        return result

    mode = "progress"
    row_list = [list(r) for _, r in df.iterrows()]
    i = 0
    while i < len(row_list):
        vals = [format_cell_value(v) for v in row_list[i]]
        non_empty = [v for v in vals if v]
        if not non_empty:
            i += 1
            continue

        first_non_empty = non_empty[0]
        if first_non_empty == "■テスト状況":
            mode = "test_status"
            i += 1
            continue
        if first_non_empty == "■完了":
            mode = "completed"
            i += 1
            continue
        if first_non_empty in ("■対応状況", "■今週作業", "■残課題"):
            sec = _extract_section_texts(row_list, i)
            result["status"] = sec.get("■対応状況", "")
            result["next_work"] = sec.get("■今週作業", "")
            result["issues"] = sec.get("■残課題", "")
            break

        if "製品名" in vals and "担当者" in vals:
            h_indices = [idx for idx, v in enumerate(vals) if v != ""]
            headers = [vals[idx] for idx in h_indices]
            data_rows: List[List[Any]] = []
            j = i + 1
            while j < len(row_list):
                next_vals = [format_cell_value(v) for v in row_list[j]]
                next_non_empty = [v for v in next_vals if v]
                if not next_non_empty:
                    break
                if next_non_empty[0].startswith("■") or ("製品名" in next_vals and "担当者" in next_vals):
                    break
                data_rows.append([row_list[j][idx] if idx < len(row_list[j]) else "" for idx in h_indices])
                j += 1

            if mode == "progress" and not result["progress_headers"]:
                result["progress_headers"] = headers
                result["progress_rows"] = data_rows
            elif mode == "test_status":
                prod_title = format_cell_value(data_rows[0][0]) if data_rows else "テスト状況"
                result["test_status_tables"].append((prod_title, headers, data_rows))
            elif mode == "completed":
                prod_title = format_cell_value(data_rows[0][0]) if data_rows else "完了"
                result["completed_tables"].append((prod_title, headers, data_rows))

            i = j
            continue

        i += 1

    return result


def parse_ketugou_sheet(df_raw: pd.DataFrame) -> Dict[str, Any]:
    """
    新フォーマットの「結合試験」シートを解析する。
    α版テスト・β版テスト・■対応状況・■今週作業・■残課題 を抽出する。
    """
    df = df_raw.dropna(how="all").dropna(axis=1, how="all").copy()
    result: Dict[str, Any] = {
        "alpha_headers": [],
        "alpha_rows": [],
        "beta_headers": [],
        "beta_rows": [],
        "status": "",
        "next_work": "",
        "issues": "",
    }
    if df.empty:
        return result

    section = "alpha"
    row_list = [list(r) for _, r in df.iterrows()]
    i = 0
    while i < len(row_list):
        vals = [format_cell_value(v) for v in row_list[i]]
        non_empty = [v for v in vals if v]
        if not non_empty:
            i += 1
            continue

        first_non_empty = non_empty[0]
        if "α版テスト" in first_non_empty:
            section = "alpha"
            i += 1
            continue
        if "β版テスト" in first_non_empty:
            section = "beta"
            i += 1
            continue
        if first_non_empty in ("■対応状況", "■今週作業", "■残課題"):
            sec = _extract_section_texts(row_list, i)
            result["status"] = sec.get("■対応状況", "")
            result["next_work"] = sec.get("■今週作業", "")
            result["issues"] = sec.get("■残課題", "")
            break

        if "製品名" in vals:
            h_indices = [idx for idx, v in enumerate(vals) if v != ""]
            headers = [vals[idx] for idx in h_indices]
            data_rows: List[List[Any]] = []
            j = i + 1
            while j < len(row_list):
                next_vals = [format_cell_value(v) for v in row_list[j]]
                next_non_empty = [v for v in next_vals if v]
                if not next_non_empty:
                    break
                if (
                    "α版テスト" in next_non_empty[0]
                    or "β版テスト" in next_non_empty[0]
                    or next_non_empty[0].startswith("■")
                    or "製品名" in next_vals
                ):
                    break
                data_rows.append([row_list[j][idx] if idx < len(row_list[j]) else "" for idx in h_indices])
                j += 1

            if section == "alpha":
                result["alpha_headers"] = headers
                result["alpha_rows"] = data_rows
            else:
                result["beta_headers"] = headers
                result["beta_rows"] = data_rows
            i = j
            continue

        i += 1

    return result


def parse_simple_section_sheet(df_raw: pd.DataFrame) -> Dict[str, str]:
    """■対応状況 / ■今週作業 / ■残課題 / ■今後のスケジュール を持つ単一構成シートを解析する"""
    df = df_raw.dropna(how="all").dropna(axis=1, how="all").copy()
    if df.empty:
        return {}
    row_list = [list(r) for _, r in df.iterrows()]
    return _extract_section_texts(row_list, 0)


def _parse_week_rows(row_list: List[List[Any]], start_idx: int) -> Tuple[List[List[str]], int]:
    """曜日ヘッダ（月〜金）以降にある週次データ行を抽出する"""
    rows: List[List[str]] = []
    weekdays = {"月", "火", "水", "木", "金"}
    idx = start_idx
    while idx < len(row_list):
        d_vals = [format_cell_value(v) for v in row_list[idx]]
        d_non_empty = [v for v in d_vals if v]
        if not d_non_empty:
            idx += 1
            continue
        first_d = d_non_empty[0]
        if first_d.startswith("■") or ("月" in d_vals and "火" in d_vals and "水" in d_vals):
            break
        if first_d not in weekdays:
            wk_label = first_d
            lbl_pos = d_vals.index(first_d)
            after_lbl = d_vals[lbl_pos + 1:]
            if len(after_lbl) >= 5:
                day_cells = after_lbl[-5:]
            else:
                day_cells = (after_lbl + [""] * 5)[:5]
            rows.append([wk_label] + day_cells)
        idx += 1
    return rows, idx


def parse_vr_sheet(df_raw: pd.DataFrame) -> Dict[str, Any]:
    """「VR-Cloud サーバチェック」シートを解析する"""
    df = df_raw.dropna(how="all").dropna(axis=1, how="all").copy()
    result: Dict[str, Any] = {"vr_rows": [], "next_work": "", "issues": ""}
    if df.empty:
        return result

    row_list = [list(r) for _, r in df.iterrows()]
    i = 0
    while i < len(row_list):
        vals = [format_cell_value(v) for v in row_list[i]]
        non_empty = [v for v in vals if v]
        if not non_empty:
            i += 1
            continue
        if "月" in vals and "火" in vals and "水" in vals:
            w_rows, next_i = _parse_week_rows(row_list, i + 1)
            if w_rows:
                result["vr_rows"].extend(w_rows)
            i = next_i
            continue
        if non_empty[0] in ("■今週作業", "■残課題"):
            sec = _extract_section_texts(row_list, i)
            if "■今週作業" in sec:
                result["next_work"] = sec["■今週作業"]
            if "■残課題" in sec:
                result["issues"] = sec["■残課題"]
            break
        i += 1
    return result


def parse_seminar_sheet(df_raw: pd.DataFrame) -> Dict[str, Any]:
    """「セミナー報告」シートを解析する"""
    df = df_raw.dropna(how="all").dropna(axis=1, how="all").copy()
    result: Dict[str, Any] = {"last_rows": [], "this_rows": [], "issues": ""}
    if df.empty:
        return result

    row_list = [list(r) for _, r in df.iterrows()]
    mode = "last"
    i = 0
    while i < len(row_list):
        vals = [format_cell_value(v) for v in row_list[i]]
        non_empty = [v for v in vals if v]
        if not non_empty:
            i += 1
            continue
        first = non_empty[0]
        if first == "■対応状況":
            mode = "last"
            i += 1
            continue
        if first == "■今週作業":
            mode = "this"
            i += 1
            continue
        if first == "■残課題":
            sec = _extract_section_texts(row_list, i)
            result["issues"] = sec.get("■残課題", "")
            break
        if "月" in vals and "火" in vals and "水" in vals:
            w_rows, next_i = _parse_week_rows(row_list, i + 1)
            if mode == "last" and w_rows:
                result["last_rows"].extend(w_rows)
            elif mode == "this" and w_rows:
                result["this_rows"].extend(w_rows)
            i = next_i
            continue
        i += 1
    return result


def parse_excel_workbook(uploaded_file) -> Dict[str, Any]:
    """Excelワークブックを解析して週報データ構造にまとめる（全シート対応）"""
    excel_file = pd.ExcelFile(uploaded_file)
    parsed: Dict[str, Any] = {
        "sheet_names": excel_file.sheet_names,
        "sogo": {"pkg": ([], [], ""), "sys": ([], [], ""), "next_work": "", "issues": ""},
        "kaizen": {
            "progress_headers": [],
            "progress_rows": [],
            "test_status_tables": [],
            "completed_tables": [],
            "status": "",
            "next_work": "",
            "issues": "",
        },
        "ketugou": {
            "alpha_headers": [],
            "alpha_rows": [],
            "beta_headers": [],
            "beta_rows": [],
            "status": "",
            "next_work": "",
            "issues": "",
        },
        "ucwin": {},
        "vr": {"vr_rows": [], "next_work": "", "issues": ""},
        "other": {},
        "seminar": {"last_rows": [], "this_rows": [], "issues": ""},
        "bcms": {},
        "symposium": {},
        "pc": {},
        "dev": {},
    }

    for name in excel_file.sheet_names:
        df_raw = pd.read_excel(excel_file, sheet_name=name, header=None)
        norm_name = re.sub(r"[\s\u3000]+", "", name)

        if "総合試験" in norm_name:
            parsed["sogo"] = parse_sogo_sheet(df_raw)
        elif "改善テスト" in norm_name:
            parsed["kaizen"] = parse_kaizen_sheet(df_raw)
        elif "結合試験" in norm_name:
            parsed["ketugou"] = parse_ketugou_sheet(df_raw)
        elif "UC-winRoad" in norm_name or "UC-win/Road" in norm_name:
            parsed["ucwin"] = parse_simple_section_sheet(df_raw)
        elif "VR-Cloud" in norm_name:
            parsed["vr"] = parse_vr_sheet(df_raw)
        elif "その他テスト" in norm_name:
            parsed["other"] = parse_simple_section_sheet(df_raw)
        elif "セミナー報告" in norm_name:
            parsed["seminar"] = parse_seminar_sheet(df_raw)
        elif "BCMS" in norm_name or "サポート窓口業務継続" in norm_name:
            parsed["bcms"] = parse_simple_section_sheet(df_raw)
        elif "シンポジウム" in norm_name:
            parsed["symposium"] = parse_simple_section_sheet(df_raw)
        elif "PC廃棄" in norm_name:
            parsed["pc"] = parse_simple_section_sheet(df_raw)
        elif "開発一般サポート" in norm_name:
            parsed["dev"] = parse_simple_section_sheet(df_raw)

    return parsed


BIZ_FISCAL_START_MONTH = 10  # 業務状況テーブルは10月始まり（10月〜9月）


def mark_biz_months(biz_rows: List[List[Any]], report_month: int) -> List[List[Any]]:
    """全案件の月列に●を付ける（期首の10月から報告日の月まで）。業務名・担当列(先頭2列)は変更しない"""
    last_idx = (report_month - BIZ_FISCAL_START_MONTH) % 12  # 0=10月, 1=11月, ... 11=9月
    marked: List[List[Any]] = []
    for row in biz_rows:
        head, months = list(row[:2]), list(row[2:])
        months = ["●" if i <= last_idx else "" for i in range(len(months))]
        marked.append(head + months)
    return marked


def build_test_team_markdown(cfg: Dict[str, Any], excel_data: Dict[str, Any]) -> str:
    """test team 形式のMarkdownを生成する"""
    team_name = cfg["team_name"]
    report_date_str = cfg["report_date_str"]

    # 1. 業務一覧テーブル
    biz_headers = ["業務名", "担当", "10月", "11月", "12月", "1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月"]
    biz_table_md = render_md_table(biz_headers, cfg["biz_rows"], left_align=False)

    staff_blocks: List[str] = []
    for member, tasks in cfg["staff_tasks"].items():
        staff_blocks.append(f"#### {member}\n{lines_to_md_bullets(tasks)}")
    staff_md = "\n\n".join(staff_blocks)

    # 2. セミナー日程テーブル
    sem_headers = ["日付", "月", "火", "水", "木", "金"]
    sem_table_md = render_md_table(sem_headers, cfg["seminar_schedule_rows"], left_align=True)

    # 3. 総合試験（パッケージ系・システム系）
    sogo: Dict[str, Any] = excel_data.get("sogo", {})
    pkg_h, pkg_r, pkg_sum = sogo.get("pkg", ([], [], ""))
    sys_h, sys_r, sys_sum = sogo.get("sys", ([], [], ""))
    pkg_count_line = f"**{pkg_sum}**" if pkg_sum else f"**終了 {len(pkg_r)}件 テスト中 なし**"
    sys_count_line = f"**{sys_sum}**" if sys_sum else f"**終了 {len(sys_r)}件 テスト中 なし**"
    pkg_table_md = render_md_table(pkg_h, pkg_r, left_align=True) if pkg_h and pkg_r else "該当データなし"
    sys_table_md = render_md_table(sys_h, sys_r, left_align=True) if sys_h and sys_r else "該当データなし"

    # 4. 改善テスト
    kaizen: Dict[str, Any] = excel_data.get("kaizen", {})
    kz_h = kaizen.get("progress_headers", [])
    kz_r = kaizen.get("progress_rows", [])
    kz_table_md = render_md_table(kz_h, kz_r, left_align=False) if kz_h and kz_r else "該当データなし"

    kz_status_parts: List[str] = []
    for prod_title, t_h, t_r in kaizen.get("test_status_tables", []):
        sub_h = [col for col in t_h if col != "製品名"]
        sub_rows = [[val for col, val in zip(t_h, r) if col != "製品名"] for r in t_r]
        kz_status_parts.append(f"##### {prod_title}\n\n{render_md_table(sub_h, sub_rows, left_align=False)}")
    kz_status_md = "\n\n".join(kz_status_parts) if kz_status_parts else "ー"

    kz_completed_parts: List[str] = []
    for prod_title, t_h, t_r in kaizen.get("completed_tables", []):
        sub_h = [col for col in t_h if col != "製品名"]
        sub_rows = [[val for col, val in zip(t_h, r) if col != "製品名"] for r in t_r]
        kz_completed_parts.append(f"##### {prod_title}\n\n{render_md_table(sub_h, sub_rows, left_align=False)}")
    kz_completed_section = ""
    if kz_completed_parts:
        kz_completed_section = "\n\n#### ■完了\n\n" + "\n\n".join(kz_completed_parts)

    # 5. 結合試験(αβ版テスト)
    ketugou: Dict[str, Any] = excel_data.get("ketugou", {})
    a_h = ketugou.get("alpha_headers", [])
    a_r = ketugou.get("alpha_rows", [])
    b_h = ketugou.get("beta_headers", [])
    b_r = ketugou.get("beta_rows", [])
    alpha_table_md = render_md_table(a_h, a_r, left_align=False) if a_h and a_r else "該当データなし"
    beta_table_md = render_md_table(b_h, b_r, left_align=False) if b_h and b_r else "該当データなし"

    # 6. VR-Cloud / セミナー報告表
    wk_headers = ["", "月", "火", "水", "木", "金"]
    vr_table_md = render_md_table(wk_headers, cfg["vr_rows"], left_align=True)
    sem_last_md = render_md_table(wk_headers, cfg["sem_last_rows"], left_align=True)
    sem_this_md = render_md_table(wk_headers, cfg["sem_this_rows"], left_align=True)

    return f"""# {team_name} 週間報告（{report_date_str}）

<!------------ ここは編集しないこと-------------------->
<style>
  table thead th {{
    background-color: #CCFFFF; /* ライトブルー */
  }}
</style>
<!------------ ここは編集しないこと-------------------->

## ▼業務一覧（担当：スタッフ全員）

### ■業務状況

{biz_table_md}

{staff_md}

---

### ■セミナー日程
- [セミナーサイト](https://seminar.forum8.co.jp/calendar/)
- URL発行  
  - [セミナーURL発行](https://zoom.us/signin)  
  - [Passwords](https://www.graviness.com/app/pwg/)  
  - [運用マニュアル](https://intra.forum8.co.jp/kaihatu/kaihatsu1/TESTチーム/品質レビュー/Webセミナー運用マニュアル_ver.1.0.2.pdf)  
  - [Live受講マニュアル](https://intra.forum8.co.jp/kaihatu/kaihatsu1/TESTチーム/品質レビュー/セミナー用zoomURL作成方法（Live受講）.pdf)
  - zoomアンケート登録準備  
  - [zoomセミナー管理](http://192.168.0.199:8000/)  
  - [ZOOMアンケート管理手順](https://intra.forum8.co.jp/integrated_ms/education/report_files/ZOOMアンケート管理手順.htm)

{sem_table_md}

---

## ▼先週の試験報告

### ■システム試験（総合試験）

#### ■概要
{lines_to_md_bullets(cfg["sogo_overview"])}

#### ■対応状況

##### ▼パッケージ系  
{pkg_count_line}

{pkg_table_md}

##### ▼システム系  
{sys_count_line}

{sys_table_md}

#### ■今週作業
{lines_to_md_bullets(cfg["sogo_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["sogo_issues"])}

---

### ■改善テスト

#### ■概要
[<a href="https://intra.forum8.co.jp/kaihatu/kaihatsu1/TEST%E3%83%81%E3%83%BC%E3%83%A0/%E3%83%86%E3%82%B9%E3%83%88%E5%AF%BE%E5%BF%9C%E8%A3%BD%E5%93%81%E5%84%AA%E5%85%88%E3%83%AA%E3%82%B9%E3%83%88%E5%85%BC%E8%A8%88%E7%94%BB%E8%A1%A8.jpg" target="_blank" rel="noopener noreferrer">対応製品の優先度リスト</a>] [<a href="https://intra.forum8.co.jp/kaihatu/kaihatsu1/TEST%E3%83%81%E3%83%BC%E3%83%A0/改善テスト不具合・要望指摘状況.htm" target="_blank" rel="noopener noreferrer">実施製品不具合・要望指摘状況</a>] [<a href="https://intra.forum8.co.jp/kaihatu/kaihatsu1/TEST%E3%83%81%E3%83%BC%E3%83%A0/テスト実施製品のユーザ不具合報告数推移_202607時点.xlsx" target="_blank" rel="noopener noreferrer">実施製品のユーザ不具合報告数推移</a>]

{lines_to_md_bullets(cfg["kaizen_overview"])}


#### ■対応状況  
{lines_to_md_bullets(cfg["kaizen_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["kaizen_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["kaizen_issues"])}

{kz_table_md}

#### ■テスト状況

{kz_status_md}{kz_completed_section}

---

### ■結合試験(αβ版テスト)

#### ■概要
{lines_to_md_bullets(cfg["ketugou_overview"])}

#### ■対応状況
{lines_to_md_bullets(cfg["ketugou_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["ketugou_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["ketugou_issues"])}

##### ・α版テスト

{alpha_table_md}

##### ・β版テスト
{beta_table_md}

---

### ■UC-win/Road テスト

#### ■概要
{lines_to_md_bullets(cfg["ucwin_overview"])}

#### ■対応状況
{lines_to_md_bullets(cfg["ucwin_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["ucwin_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["ucwin_issues"])}

---

### ■VR-Cloud サーバチェック

#### ■概要
{lines_to_md_bullets(cfg["vr_overview"])}

#### ■対応状況

{vr_table_md}

#### ■今週作業
{lines_to_md_bullets(cfg["vr_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["vr_issues"])}

---

### ■その他テスト(システム開発Groupからの依頼等一時的なテスト対応等)

#### ■対応状況
{lines_to_md_bullets(cfg["other_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["other_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["other_issues"])}

---

## ▼テスト以外の業務

### ■セミナー報告

#### ■概要
{lines_to_md_bullets(cfg["sem_overview"])}

#### ■対応状況

**・先週のセミナー対応状況**

{sem_last_md}

#### ■今週作業

**・今週のセミナー対応予定**

{sem_this_md}

#### ■残課題
{lines_to_md_bullets(cfg["sem_issues"])}

---

### ■サポート窓口業務継続（BCMS）
[<a href="https://intra.forum8.co.jp/ISO22301/BCM/body/view/BCM%E6%BC%94%E7%BF%92%E5%AE%9F%E6%96%BD%E8%A8%88%E7%94%BB%E6%9B%B8.htm" target="_blank" rel="noopener noreferrer">演習計画書</a>] [<a href="https://intra.forum8.co.jp/ISO22301/BCM/body/view/%E3%82%B5%E3%83%9D%E3%83%BC%E3%83%88%E7%AA%93%E5%8F%A3%E6%A5%AD%E5%8B%99%E7%B6%99%E7%B6%9A%E8%A8%93%E7%B7%B4%E5%A0%B1%E5%91%8A%E6%9B%B8.html" target="_blank" rel="noopener noreferrer">議事録</a>]

#### ■対応状況
{lines_to_md_bullets(cfg["bcms_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["bcms_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["bcms_issues"])}

---

### ■ソフトウェア・品質シンポジウム

#### ■概要
{lines_to_md_bullets(cfg["sym_overview"])}

#### ■対応状況
{lines_to_md_bullets(cfg["sym_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["sym_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["sym_issues"])}
  
#### ■今後のスケジュール
{lines_to_md_bullets(cfg["sym_schedule"])}

---

### ■PC廃棄
[<a href="https://starteam.forum8.co.jp/redmine/projects/systemdev_proj_rep/wiki/PC%E5%BB%83%E6%A3%84%E7%8A%B6%E6%B3%81" target="_blank" rel="noopener noreferrer">作業状況</a> ]

#### ■対応状況
{lines_to_md_bullets(cfg["pc_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["pc_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["pc_issues"])}

---

### ■開発一般サポート関連

#### ■対応状況
{lines_to_md_bullets(cfg["dev_status"])}

#### ■今週作業
{lines_to_md_bullets(cfg["dev_next"])}

#### ■残課題
{lines_to_md_bullets(cfg["dev_issues"])}

---

[<a href="https://intra.forum8.co.jp/kaihatu/kaihatsu1/TEST%E3%83%81%E3%83%BC%E3%83%A0/過去の報告.html" target="_blank" rel="noopener noreferrer">過去の報告</a> ]

---
"""


def get_default_cfg() -> Dict[str, Any]:
    """週報フォーマットの初期設定値を返す"""
    return {
        "team_name": "TESTチーム",
        "report_date_str": "2026年11月30日",
        "biz_rows": [
            ["総合試験", "岡本、平野、駒宮、小池", "●", "●", "", "", "", "", "", "", "", "", "", ""],
            ["改善テスト", "平野、小池、駒宮、鈴木", "●", "●", "", "", "", "", "", "", "", "", "", ""],
            ["結合試験(αβテスト)", "駒宮、小池", "●", "●", "", "", "", "", "", "", "", "", "", ""],
            ["VR-Cloudサーバーチェック", "平野、駒宮、小池", "●", "●", "", "", "", "", "", "", "", "", "", ""],
            ["セミナー準備（会場、URL、アンケート）", "平野、駒宮、小池、鈴木", "●", "●", "", "", "", "", "", "", "", "", "", ""],
            ["UC-win/Road テスト", "平野、小池、駒宮、鈴木", "●", "●", "", "", "", "", "", "", "", "", "", ""],
        ],
        "staff_tasks": {
            "平野": "総合試験\n改善TEST\nセミナー関連\nVR-Cloudチェック\nUC-win/Road テスト",
            "小池": "総合試験\n改善TEST\nセミナー関連\nVR-Cloudチェック\nUC-win/Road テスト",
            "駒宮": "総合試験\n結合試験(αβ版TEST)\n改善TEST\nセミナー関連\nVR-Cloudチェック\nUC-win/Road テスト",
            "鈴木": "セミナー関連\nUC-win/Road テスト\n改善TEST",
            "岡本": "総合試験（全日）",
        },
        "seminar_schedule_rows": [
            [
                "11/30週",
                "–",
                "–",
                "■エンジニアのプログラミング入門体験セミナー(体験)",
                "■DesignBuilder体験セミナー(体験)",
                "■鉄筋コンクリートの基礎セミナー(有償)",
            ],
            [
                "12/7週",
                "–",
                "■BOXカルバートの設計・3D配筋セミナー(有償)",
                "–",
                "■橋脚の設計・3D配筋（R7／H29道示対応）／橋脚の復元設計セミナー(有償)",
                "■地盤解析シリーズ体験セミナー（ベトナム語）",
            ],
            [
                "12/14週",
                "–",
                "■UC-1 Cloud Complete 新製品体験セミナー(体験)",
                "■Engineer's Studio®体験セミナー（中国語）\n■浸水氾濫解析システム／小規模河川の氾濫推定計算 新製品体験セミナー(体験)",
                "■コンクリート打設管理システム 新製品体験セミナー(体験)",
                "■表現技術検定(クラウド-AI)\n■橋梁下部工設計（R7／H29道示対応）体験セミナー(体験)\n■Engineer's Studio®体験セミナー（英語）",
            ],
            [
                "12/21週",
                "–",
                "■UC-win/Road・VRセミナー(有償)",
                "■橋台の設計・3D配筋（R7／H29道示対応）セミナー(有償)\n■Allplan体験セミナー（中国語）",
                "–",
                "■ブロックUIプログラミングツールで学ぶ ジュニア・プログラミング・セミナー(有償)",
            ],
        ],
        "sogo_overview": (
            "リリース工程内で開発部署から依頼されるメジャーバージョンアップ版製品、マイナーバージョンアップ版製品、保守版製品、受託製品の全製品を対象とする。\n"
            "開発部署から提供されるチェックリストに従って、基本動作の確認、サンプルデータの動作確認、新旧バージョン比較などのテストを行い、合否判定を行う。"
        ),
        "sogo_next": "テスト依頼があり次第随時対応予定",
        "sogo_issues": "なし",
        "kaizen_overview": (
            "ライセンス数100件以上で不具合数が増加傾向の製品から10製品を選定し、テスト担当者が自主的に不具合をあぶりだすためのテストを実施。\n"
            "対応製品の全機能を対象に、テスト担当者が自らテスト項目を拾い上げ、チェックリストを作成し、製品担当部署の担当者等に内容の確認を依頼する。\n"
            "確認後に、同担当者がテストを行い、発見した不具合や要望はBTSに登録して、製品担当者に報告する。\n"
            "修正が反映されたら適宜修正確認を行い、修正が確認出来たらBTSの状態を修正確認済みに変更し、問題がある場合は未修正に変更する。"
        ),
        "kaizen_status": "2製品テスト対応中、2製品チェックリスト作成中",
        "kaizen_next": "テスト対応、チェックリスト作成対応を継続",
        "kaizen_issues": "なし",
        "ketugou_overview": (
            "コーディング完了後のテスト工程内で開発部署から依頼されるUC-1メジャーバージョンアップ版製品を対象とする。\n"
            "開発レビューに参加後、対応製品の新機能を中心にテストを行い、発見した不具合や要望はBTSに登録して、製品担当者に報告する。\n"
            "修正が反映されたら適宜修正確認を行い、修正が確認出来たらBTSの状態を修正確認済みに変更し、問題がある場合は未修正に変更する。"
        ),
        "ketugou_status": (
            "橋台の設計・3D配筋(R7／H29道示対応) Ver.10.1.0のテスト対応、リリース工程でのデグレード試験対応\n"
            "ラーメン式橋台の設計・3D配筋(R7／H29道示対応) Ver.1のテスト対応\n"
            "浸水氾濫解析システムVer.2の仕様レビュー参加(11/26)"
        ),
        "ketugou_next": (
            "ラーメン式橋台の設計・3D配筋(R7／H29道示対応) Ver.1のテスト対応、リリース工程でのデグレード試験対応\n"
            "ウェルポイント・ディープウェル工法の設計計算 Ver.3の仕様レビュー参加(12/1)"
        ),
        "ketugou_issues": "なし",
        "ucwin_overview": "本社ショールームに設置されている7chDS、安全運転Sim、自転車Simを使用し、UC-win/Road ver19のマルチユーザ機能のテストを実施。",
        "ucwin_status": "なし",
        "ucwin_next": "なし",
        "ucwin_issues": "Ver.19.1.0がリリースされ次第、再度テストを実施",
        "vr_overview": (
            "毎日、朝・夕にVR-Cloud clientを使用して、VR-Cloudサーバ上のデータの動作確認を実施。\n"
            "アクセスできない場合は、リモートでサーバにアクセスして復旧対応を実施後に再度動作確認を実施する。\n"
            "リモートで復旧できなかった場合は、サーバ管理者に復旧対応を依頼し、復旧の連絡があり次第再度動作確認を実施する。"
        ),
        "vr_rows": [
            [
                "11/23週",
                "祝日のため対応なし",
                "朝:問題なし\n夕方:問題なし",
                "朝:問題なし\n夕方:問題なし",
                "朝:問題なし\n夕方:問題なし",
                "朝:問題なし\n夕方:問題なし",
            ]
        ],
        "vr_next": "11/30～12/4の各日朝・夕の2回テストを実施",
        "vr_issues": "なし",
        "other_status": "対応なし",
        "other_next": "依頼があれば対応",
        "other_issues": "なし",
        "sem_overview": "FORUM8 セミナー会場準備、zoomセミナー＆各種ミーティング用URL発行対応",
        "sem_last_rows": [
            [
                "11/23週",
                "–",
                "–",
                "■UC-win/Road・DS体験セミナー（ベトナム語）\n・Zoom対応",
                "■メタバニアF8VPS体験セミナー(体験)\n・Zoom対応",
                "■構造解析入門セミナー(有償)\n・Zoom対応\n・会場対応",
            ]
        ],
        "sem_this_rows": [
            [
                "11/30週",
                "–",
                "–",
                "■エンジニアのプログラミング入門体験セミナー(体験)\n・Zoom対応",
                "■DesignBuilder体験セミナー(体験)\n・Zoom対応\n・会場対応",
                "■鉄筋コンクリートの基礎セミナー(有償)・Zoom対応\n・会場対応",
            ]
        ],
        "sem_issues": "なし",
        "bcms_status": "なし",
        "bcms_next": "12月分の問い合わせ演習実施日程の検討",
        "bcms_issues": "なし",
        "sym_overview": "武井副社長よりUC-1の設計成果チェック支援システム（システムA）を活用したテストの成果について投稿するよう指示があり、AIを活用した取り組みも含め、過年度に投稿した論文内容をブラッシュアップしたうえで投稿を行う。",
        "sym_status": (
            "投稿内容の検討\n"
            "  投稿内容は、システムAが対応している構造物（BOXカルバート、擁壁、橋台、橋脚）の製品テストにおける活用事例をベースに作成する予定。\n"
            "  BOXカルバートの改善テスト対応と並行して内容を整理し、アブストラクトの作成を進める。\n"
            "  AI活用は、データベースに登録されているデータの傾向から、回帰曲線グラフの結果の判定理由を瞬時にAIで得られるといったような、テストの結果判定の効率化の部分での活用を行う。\n"
            "提出用アブストラクトの作成\n"
            "  ねらい(作成完了:100%)\n"
            "  実施概要(作成中:75%)\n"
            "  実施結果(未着手)\n"
            "  結論(未着手)\n"
            "鈴木社員に、AI活用部分の整備を依頼\n"
            "  12月11日までにシステムA データ統合の不備の修正、データベース分析アプリの作成"
        ),
        "sym_next": "内容の検討、提出用アブストラクトの作成",
        "sym_issues": "経営層への確認依頼\n発表用PPT資料の作成",
        "sym_schedule": (
            "2026年11月～2027年2月：投稿内容の検討、提出用アブストラクトの作成\n"
            "2027年3月：経営層への確認依頼および指摘事項への対応\n"
            "2027年4月～5月：アブストラクト提出（現時点で詳細スケジュールは未定だが、4～5月頃を予定）\n"
            "2027年6月：採否結果通知\n"
            "2027年7月～8月：発表用PPT資料の作成"
        ),
        "pc_status": (
            "宮本主事から依頼があった分のPCについて指定の置き場所に配置し待機\n"
            "資産管理シールが貼られているPCのCPUすべてが第7世代以前であることを確認\n"
            "デスクトップPC 10台のうち、1台が第9世代のCPUで残りの9台は第7世代以前のCPUのPC\n"
            "ノートPCについて情報が得られたものは整理\n"
            "型番など情報が不明なノートPC、データ消去していないディスクの証明書以外整理済み\n"
            "整理したエクセルファイル提出"
        ),
        "pc_next": "なし",
        "pc_issues": "なし",
        "dev_status": "対応なし",
        "dev_next": "依頼があれば対応",
        "dev_issues": "なし",
    }


def apply_excel_texts_to_cfg(cfg: Dict[str, Any], excel_data: Dict[str, Any]) -> None:
    """Excelファイル内の各シートの報告内容を cfg に反映する"""
    sogo = excel_data.get("sogo", {})
    if sogo.get("next_work"):
        cfg["sogo_next"] = sogo["next_work"]
    if sogo.get("issues"):
        cfg["sogo_issues"] = sogo["issues"]

    kaizen = excel_data.get("kaizen", {})
    if kaizen.get("status"):
        cfg["kaizen_status"] = kaizen["status"]
    if kaizen.get("next_work"):
        cfg["kaizen_next"] = kaizen["next_work"]
    if kaizen.get("issues"):
        cfg["kaizen_issues"] = kaizen["issues"]

    ketugou = excel_data.get("ketugou", {})
    if ketugou.get("status"):
        cfg["ketugou_status"] = ketugou["status"]
    if ketugou.get("next_work"):
        cfg["ketugou_next"] = ketugou["next_work"]
    if ketugou.get("issues"):
        cfg["ketugou_issues"] = ketugou["issues"]

    ucwin = excel_data.get("ucwin", {})
    if ucwin.get("■対応状況"):
        cfg["ucwin_status"] = ucwin["■対応状況"]
    if ucwin.get("■今週作業"):
        cfg["ucwin_next"] = ucwin["■今週作業"]
    if ucwin.get("■残課題"):
        cfg["ucwin_issues"] = ucwin["■残課題"]

    vr = excel_data.get("vr", {})
    if vr.get("vr_rows"):
        cfg["vr_rows"] = vr["vr_rows"]
    if vr.get("next_work"):
        cfg["vr_next"] = vr["next_work"]
    if vr.get("issues"):
        cfg["vr_issues"] = vr["issues"]

    other = excel_data.get("other", {})
    if other.get("■対応状況"):
        cfg["other_status"] = other["■対応状況"]
    if other.get("■今週作業"):
        cfg["other_next"] = other["■今週作業"]
    if other.get("■残課題"):
        cfg["other_issues"] = other["■残課題"]

    seminar = excel_data.get("seminar", {})
    if seminar.get("last_rows"):
        cfg["sem_last_rows"] = seminar["last_rows"]
    if seminar.get("this_rows"):
        cfg["sem_this_rows"] = seminar["this_rows"]
    if seminar.get("issues"):
        cfg["sem_issues"] = seminar["issues"]

    bcms = excel_data.get("bcms", {})
    if bcms.get("■対応状況"):
        cfg["bcms_status"] = bcms["■対応状況"]
    if bcms.get("■今週作業"):
        cfg["bcms_next"] = bcms["■今週作業"]
    if bcms.get("■残課題"):
        cfg["bcms_issues"] = bcms["■残課題"]

    symposium = excel_data.get("symposium", {})
    if symposium.get("■対応状況"):
        cfg["sym_status"] = symposium["■対応状況"]
    if symposium.get("■今週作業"):
        cfg["sym_next"] = symposium["■今週作業"]
    if symposium.get("■残課題"):
        cfg["sym_issues"] = symposium["■残課題"]
    if symposium.get("■今後のスケジュール"):
        cfg["sym_schedule"] = symposium["■今後のスケジュール"]

    pc = excel_data.get("pc", {})
    if pc.get("■対応状況"):
        cfg["pc_status"] = pc["■対応状況"]
    if pc.get("■今週作業"):
        cfg["pc_next"] = pc["■今週作業"]
    if pc.get("■残課題"):
        cfg["pc_issues"] = pc["■残課題"]

    dev = excel_data.get("dev", {})
    if dev.get("■対応状況"):
        cfg["dev_status"] = dev["■対応状況"]
    if dev.get("■今週作業"):
        cfg["dev_next"] = dev["■今週作業"]
    if dev.get("■残課題"):
        cfg["dev_issues"] = dev["■残課題"]


def main() -> None:
    st.set_page_config(page_title="週報自動生成ツール（Markdown出力）", layout="wide")
    st.title("📝 週報自動生成ツール")
    st.caption("週報Markdownフォーマットに合わせて、Excel報告データから .md ファイルを自動生成します。")

    cfg = get_default_cfg()

    uploaded_file = st.file_uploader(
        "案件報告Excelファイル（.xlsx / .xls）をアップロードしてください",
        type=["xlsx", "xls"],
    )

    if uploaded_file is not None:
        try:
            excel_data = parse_excel_workbook(uploaded_file)
            apply_excel_texts_to_cfg(cfg, excel_data)
            st.success(f"読み込み完了: {', '.join(excel_data['sheet_names'])}")
        except Exception as e:
            st.error(f"Excelファイルの読み込みに失敗しました: {e}")
            return
    else:
        st.info("Excelファイルを未選択のため、初期サンプルデータでプレビューを表示しています。")
        excel_data = {
            "sogo": {
                "pkg": (
                    ["*", "製品名", "種類", "依頼日", "依頼部署", "担当者", "対応時間(h)"],
                    [
                        [1, "イージースラブ・ラーメン橋の設計(部分係数法・R7道示対応) Ver.3.0.1", "受託", "2026/11/24", "UC-1開発第１Group 辰己 恵三", "岡本", 4.25],
                        [2, "深礎フレームの設計・3D配筋(R7／H29道示対応) Ver.6.0.4", "無償", "2026/11/24", "UC-1開発第１Group 辰己 恵三", "岡本", 2.5],
                    ],
                    "終了:6件 テスト中:なし",
                ),
                "sys": (
                    ["*", "製品名", "種類", "依頼日", "依頼部署", "担当者", "テスト時間"],
                    [[1, "BCP非常時連絡アプリ", "保守", "2026/11/20", "システム開発Group トーンノッパラット パランユ", "平野", 9.75]],
                    "終了 1件 テスト中 なし",
                ),
                "next_work": cfg["sogo_next"],
                "issues": cfg["sogo_issues"],
            },
            "kaizen": {
                "progress_headers": ["製品名", "担当者", "対応状況", "進捗状況"],
                "progress_rows": [
                    ["BOXカルバートの設計・3D配筋", "駒宮", "対応中", "227件中41件テスト済み(進捗率:18%)\n先週対応なし"],
                    ["柔構造樋門の設計・3D配筋", "小池", "対応中", "通常版･本体縦方向\n44件中30件テスト済み(進捗率:68%)\n先週進捗なし"],
                ],
                "test_status_tables": [
                    (
                        "柔構造樋門の設計・3D配筋",
                        ["製品名", "担当者", "テスト期間(Ver.18.1.1)", "BTS指摘件数", "テスト期間(Ver.18.1.3)", "BTS指摘件数"],
                        [["柔構造樋門の設計・3D配筋", "小池", "2026/5/15~8/4", "不具合:0\n要望:1", "2026/8/5～", "不具合:1\n要望:2"]],
                    )
                ],
                "completed_tables": [],
                "status": cfg["kaizen_status"],
                "next_work": cfg["kaizen_next"],
                "issues": cfg["kaizen_issues"],
            },
            "ketugou": {
                "alpha_headers": ["製品名", "テスト予定", "仕様レビュー", "テストレビュー", "テスト期間", "BTS指摘件数", "製品版でのデグレード試験"],
                "alpha_rows": [
                    ["ラーメン式橋台の設計・3D配筋(R7／H29道示対応) Ver.1", "2026,11", "2026/7/2", "2026/11/24", "出荷:11/30", "-", "〇"],
                ],
                "beta_headers": ["製品名", "テスト予定", "テスト期間", "BTS指摘件数", "製品版でのデグレード試験"],
                "beta_rows": [
                    ["ラーメン式橋台の設計・3D配筋(R7／H29道示対応) Ver.1", "2026,11", "β1:11/25～26\nβ2:11/26～27\n出荷:11/30", "不具合:9\n要望:0", "〇"],
                ],
                "status": cfg["ketugou_status"],
                "next_work": cfg["ketugou_next"],
                "issues": cfg["ketugou_issues"],
            },
        }

    with st.sidebar:
        st.header("基本設定")
        cfg["team_name"] = st.text_input("チーム・部署名", value=cfg["team_name"])
        report_date = st.date_input("報告日", value=datetime.date(2026, 11, 30))
        cfg["report_date_str"] = f"{report_date.year}年{report_date.month}月{report_date.day}日"
        cfg["biz_rows"] = mark_biz_months(cfg["biz_rows"], report_date.month)

        st.divider()
        st.subheader("各セクションのテキスト調整")
        with st.expander("総合試験・改善テスト・結合試験"):
            cfg["sogo_next"] = st.text_area("総合試験 今週作業", value=cfg["sogo_next"], height=70)
            cfg["sogo_issues"] = st.text_area("総合試験 残課題", value=cfg["sogo_issues"], height=60)
            cfg["kaizen_status"] = st.text_area("改善テスト 対応状況", value=cfg["kaizen_status"], height=70)
            cfg["kaizen_next"] = st.text_area("改善テスト 今週作業", value=cfg["kaizen_next"], height=70)
            cfg["kaizen_issues"] = st.text_area("改善テスト 残課題", value=cfg["kaizen_issues"], height=60)
            cfg["ketugou_status"] = st.text_area("結合試験 対応状況", value=cfg["ketugou_status"], height=90)
            cfg["ketugou_next"] = st.text_area("結合試験 今週作業", value=cfg["ketugou_next"], height=90)
            cfg["ketugou_issues"] = st.text_area("結合試験 残課題", value=cfg["ketugou_issues"], height=60)

        with st.expander("VR-Cloud・その他テスト・テスト以外"):
            cfg["vr_next"] = st.text_area("VR-Cloud 今週作業", value=cfg["vr_next"], height=70)
            cfg["bcms_next"] = st.text_area("BCMS 今週作業", value=cfg["bcms_next"], height=70)
            cfg["sym_status"] = st.text_area("シンポジウム 対応状況", value=cfg["sym_status"], height=120)
            cfg["pc_status"] = st.text_area("PC廃棄 対応状況", value=cfg["pc_status"], height=110)

    md_output = build_test_team_markdown(cfg, excel_data)
    download_filename = f"test team{report_date.strftime('%y%m%d')}.md"

    st.download_button(
        label="⬇️ Markdown週報（.md）をダウンロード",
        data=md_output.encode("utf-8"),
        file_name=download_filename,
        mime="text/markdown",
        type="primary",
    )

    tab_preview, tab_code = st.tabs(["Markdownレンダリングプレビュー", "生成Markdownソース"])
    with tab_preview:
        st.markdown(md_output, unsafe_allow_html=True)
    with tab_code:
        st.code(md_output, language="markdown")


if __name__ == "__main__":
    main()