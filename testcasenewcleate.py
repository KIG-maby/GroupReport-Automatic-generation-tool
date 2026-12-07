import fitz  # PyMuPDF
import pytesseract
from PIL import Image
import io
import os
import pandas as pd
from openai import OpenAI
import tkinter as tk
from tkinter import filedialog, messagebox, ttk, scrolledtext
import json
import re
import requests
from bs4 import BeautifulSoup
import mimetypes


from openai import OpenAI
import os

#設定
pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
os.environ["TESSDATA_PREFIX"] = r"C:\Program Files\Tesseract-OCR\tessdata"

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

#PDF → OCRテキスト抽出
def pdf_to_text_pages(pdf_path: str, log):
    log("PDFをOCR処理しています...")
    doc = fitz.open(pdf_path)
    pages = []

    for page_index in range(len(doc)):
        log(f"{page_index + 1}ページ目を処理中...")
        page = doc[page_index]

        pix = page.get_pixmap(matrix=fitz.Matrix(3, 3))
        img_data = pix.tobytes("png")
        img = Image.open(io.BytesIO(img_data))

        text = pytesseract.image_to_string(
            img,
            lang="jpn",
            config="--psm 6 --oem 3"
        )
        pages.append(text)

        log(f"OCR結果（先頭100文字）: {text[:100].replace(chr(10), ' ')}")

    return pages


#LLMでページ単位の仕様抽出
def extract_spec_from_page(page_text: str):
    prompt = f"""
あなたは、実力のある優秀なテストエンジニアです。
添付されたファイルや、指定されたURLのページの内容を抽出し、テストケースを作成してください。
テストケースは、各機能ごとに、テスト項目、テスト項目の内容を確認するための操作手順、問題ない動作が記載された期待結果の内容を分析し、作成してください。

このページから抽出できる仕様情報を JSON 配列で返してください。
抽出できない場合は空配列 [] を返してください。

形式:
[
  {{
    "feature": "",
    "screen": "",
    "steps": [],
    "inputs": [],
    "preconditions": [],
    "expected": "",
    "errors": []
  }}
]

必ず JSON 配列のみを出力してください。説明文や前置きは出力しないでください。

--- ページテキスト ---
{page_text}
"""

    response = client.chat.completions.create(
        model="gpt-4.1-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,
    )

    return response.choices[0].message.content


#JSON抽出
def extract_json(text: str):
    if not text:
        return "[]"

    text = re.sub(r"```(?:json)?", "", text, flags=re.IGNORECASE).replace("```", "")

    match = re.search(r"\[[\s\S]*\]", text)
    if match:
        return match.group(0)
    return "[]"


#仕様マージ
def merge_specs(spec_list, log=None):
    merged = []
    for i, spec in enumerate(spec_list):
        try:
            arr = json.loads(spec)
            if isinstance(arr, list):
                merged.extend(arr)
            else:
                if log:
                    log(f"仕様マージ警告: {i+1}番目の仕様が配列ではありません。")
        except Exception as e:
            if log:
                log(f"仕様マージエラー: {i+1}番目の仕様JSONの解析に失敗しました: {e}")
    if log:
        log(f"マージ後の仕様件数: {len(merged)}")
    return merged


#LLMでテストケース生成
def generate_testcases(spec_json: list, log):
    log("LLMでテストケースを生成しています...")

    if not spec_json:
        log("仕様JSONが空のため、テストケースを生成できません。")
        header = "No\tカテゴリー\tサブカテゴリー\t画面\tチェック項目\t操作手順\t入力値\t期待結果\t備考"
        return header + "\n"

    prompt = f"""
あなたは、実力のある優秀なテストエンジニアです。
抽出した内容から、ソフトウェアテストで使用するテストケースを作成してExcelで出力してください。
テストケースはExcelの各ヘッダーに下記の基準で出力してください。
・No:テストケースの番号(各機能ごとに1-1・1-2のように記載)
・カテゴリー:機能の名称などを記載
・サブカテゴリー:細かい機能の名称などを記載
・画面:画面の名称を記載
・チェック項目:テストケースの内容を記載
・操作手順:チェック項目の内容を確認するための具体的な操作手順を記載
・入力値:該当の入力項目名を記載
・期待結果:チェック項目の内容の問題ない場合の動作の内容を記載
・備考:チェック項目の内容に関する注意点やポイントがあったら記載
また、テストケースは1機能につき10～15項目ほど作成して詳細なテストケースが作成されている状態とし、テストケースの内容は重複しないようにしてください。

【重要な出力条件】
・出力形式は TSV（タブ区切り）のみ
・説明文や前置き、後置きは禁止
・コードブロック（```）は禁止
・1行目は必ずヘッダー
・2行目以降がデータ
・列は必ず 9 列
・列の順序と名前は以下と完全一致させること

ヘッダー:
"No\tカテゴリー\tサブカテゴリー\t画面\tチェック項目\t操作手順\t入力値\t期待結果\t備考"

--- 仕様JSON ---
{json.dumps(spec_json, ensure_ascii=False)}
"""

    response = client.chat.completions.create(
        model="gpt-4.1-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
    )

    tsv_text = response.choices[0].message.content or ""
    tsv_text = re.sub(r"```(?:tsv|text)?", "", tsv_text, flags=re.IGNORECASE).replace("```", "").strip()

    if "\t" not in tsv_text:
        log("警告: LLM が TSV を返していない可能性があります。ヘッダーのみを出力します。")
        header = "No\tカテゴリー\tサブカテゴリー\t画面\tチェック項目\t操作手順\t入力値\t期待結果\t備考"
        return header + "\n"

    return tsv_text


#TSV → Excel
def testcases_tsv_to_excel(tsv_text: str, output_path: str, log):
    lines = [line for line in tsv_text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("TSVテキストが空です。")

    rows = [line.split("\t") for line in lines]

    col_count = len(rows[0])
    normalized_rows = [
        row + [""] * (col_count - len(row)) if len(row) < col_count else row[:col_count]
        for row in rows
    ]

    df = pd.DataFrame(normalized_rows[1:], columns=normalized_rows[0])

    if df.empty:
        log("警告: テストケースのデータ行が存在しません（ヘッダーのみ）。")

    df.to_excel(output_path, index=False)
    log(f"Excel出力完了: {output_path}")


#URL判定
def is_url(path: str) -> bool:
    return path.startswith("http://") or path.startswith("https://")


#URL → テキスト抽出
def read_url_text(url: str, log):
    log(f"URLを読み込んでいます: {url}")
    try:
        res = requests.get(url, timeout=10)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")
        text = soup.get_text(separator="\n")
        log(f"URL読込成功（先頭100文字）: {text[:100].replace(chr(10), ' ')}")
        return [text]
    except Exception as e:
        log(f"URL読込エラー: {e}")
        return [""]


#任意ファイル → テキスト抽出
def read_any_file(path: str, log):
    ext = os.path.splitext(path)[1].lower()
    mime, _ = mimetypes.guess_type(path)

    # PDF → OCR
    if ext == ".pdf":
        return pdf_to_text_pages(path, log)

    # HTML
    if ext in [".html", ".htm"]:
        log(f"HTML読込: {path}")
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                html = f.read()
            soup = BeautifulSoup(html, "html.parser")
            text = soup.get_text(separator="\n")
            log(f"HTML読込成功（先頭100文字）: {text[:100].replace(chr(10), ' ')}")
            return [text]
        except Exception as e:
            log(f"HTML読込エラー: {e}")
            return [""]

    # 画像
    if mime and mime.startswith("image"):
        log(f"画像OCR処理: {path}")
        img = Image.open(path)
        text = pytesseract.image_to_string(img, lang="jpn", config="--psm 6 --oem 3")
        log(f"画像OCR結果（先頭100文字）: {text[:100].replace(chr(10), ' ')}")
        return [text]

    # テキスト
    if ext in [".txt", ".md", ".csv", ".log"]:
        log(f"テキスト読込: {path}")
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except:
            with open(path, "r", encoding="shift_jis", errors="ignore") as f:
                text = f.read()
        log(f"テキスト読込成功（先頭100文字）: {text[:100].replace(chr(10), ' ')}")
        return [text]

    # その他 → OCR試行
    log(f"未知ファイル → OCR試行: {path}")
    try:
        img = Image.open(path)
        text = pytesseract.image_to_string(img, lang="jpn", config="--psm 6 --oem 3")
        log(f"未知ファイルOCR結果（先頭100文字）: {text[:100].replace(chr(10), ' ')}")
        return [text]
    except Exception as e:
        log(f"未知ファイルOCR失敗: {e}")
        return [""]


#GUIアプリ
class TestCaseGeneratorGUI:
    def __init__(self, root):
        self.root = root
        root.title("テストケース自動生成ツール")
        root.geometry("750x650")
        root.resizable(False, False)

        # ファイル選択
        frame1 = ttk.LabelFrame(root, text="ファイル")
        frame1.pack(fill="x", padx=10, pady=10)

        self.pdf_path_var = tk.StringVar()
        ttk.Entry(frame1, textvariable=self.pdf_path_var, width=60).pack(side="left", padx=5)
        ttk.Button(frame1, text="参照", command=self.select_pdf).pack(side="left")

        # URL入力欄（★追加）
        frame_url = ttk.LabelFrame(root, text="WebページURL")
        frame_url.pack(fill="x", padx=10, pady=5)

        self.url_var = tk.StringVar()
        ttk.Entry(frame_url, textvariable=self.url_var, width=60).pack(side="left", padx=5)

        # 出力ファイル名
        frame2 = ttk.LabelFrame(root, text="出力先")
        frame2.pack(fill="x", padx=10, pady=10)

        ttk.Button(frame2, text="保存先を選択", command=self.select_output).pack(side="left")

        self.output_var = tk.StringVar(value="")
        ttk.Entry(frame2, textvariable=self.output_var, width=40).pack(side="left", padx=5)

        # 実行ボタン
        self.run_button = ttk.Button(root, text="テストケース生成", command=self.run)
        self.run_button.pack(pady=10)

        # バージョン情報
        ttk.Button(root, text="バージョン情報", command=self.show_version).pack(pady=5)

        # ログ表示
        frame3 = ttk.LabelFrame(root, text="ログ")
        frame3.pack(fill="both", expand=True, padx=10, pady=10)

        self.log_area = scrolledtext.ScrolledText(frame3, height=20)
        self.log_area.pack(fill="both", expand=True)

    def log(self, message):
        self.log_area.insert(tk.END, message + "\n")
        self.log_area.see(tk.END)
        self.root.update()

    def select_pdf(self):
        paths = filedialog.askopenfilenames(
            filetypes=[
                ("すべてのファイル", "*.*"),
                ("PDF files", "*.pdf"),
            ]
        )
        if paths:
            self.pdf_path_var.set(";".join(paths))

    def select_output(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".xlsx",
            filetypes=[("Excel files", "*.xlsx")],
            initialfile="testcases.xlsx"
        )
        if path:
            self.output_var.set(path)

    def run(self):
        paths = self.pdf_path_var.get().split(";")
        output_path = self.output_var.get()
        url_input = self.url_var.get().strip()

        if (not paths or paths == [""]) and not url_input:
            messagebox.showerror("エラー", "ファイルまたはURLを指定してください。")
            return

        if not output_path:
            messagebox.showerror("エラー", "出力先のExcelファイルを指定してください。")
            return

        self.run_button.config(state="disabled")
        self.log("処理を開始します...")

        try:
            all_pages = []

            # URLが指定されていれば先に処理
            if url_input:
                self.log(f"URL入力あり: {url_input}")
                all_pages.extend(read_url_text(url_input, self.log))

            # ファイル群の処理
            for path in paths:
                path = path.strip()
                if not path:
                    continue
                self.log(f"ファイル処理開始: {path}")
                if is_url(path):
                    all_pages.extend(read_url_text(path, self.log))
                else:
                    if not os.path.exists(path):
                        self.log(f"エラー: ファイルが存在しません → {path}")
                        continue
                    all_pages.extend(read_any_file(path, self.log))

            if not all_pages:
                self.log("有効なページテキストが取得できませんでした。処理を中断します。")
                messagebox.showerror("エラー", "有効なテキストが取得できませんでした。")
                return

            # 仕様抽出
            spec_list = []
            for i, page_text in enumerate(all_pages):
                self.log(f"LLMで仕様抽出中（{i+1}ページ目）...")
                spec_raw = extract_spec_from_page(page_text)
                self.log(f"LLM生出力（先頭100文字）: {spec_raw[:100].replace(chr(10), ' ')}")
                spec_json = extract_json(spec_raw)
                self.log(f"抽出JSON（先頭100文字）: {spec_json[:100].replace(chr(10), ' ')}")
                spec_list.append(spec_json)

            # 仕様マージ
            merged_spec = merge_specs(spec_list, log=self.log)

            # テストケース生成
            testcases_tsv = generate_testcases(merged_spec, self.log)
            self.log(f"生成TSV（先頭200文字）: {testcases_tsv[:200].replace(chr(10), ' / ')}")

            # Excel出力
            testcases_tsv_to_excel(testcases_tsv, output_path, self.log)

            messagebox.showinfo("完了", "テストケース生成が完了しました。")

        except Exception as e:
            messagebox.showerror("エラー", str(e))
            self.log(f"エラー発生: {e}")

        finally:
            self.run_button.config(state="normal")

    def show_version(self):
        version_win = tk.Toplevel(self.root)
        version_win.title("バージョン情報")
        version_win.geometry("350x250")
        version_win.resizable(False, False)

        ttk.Label(version_win, text="テストケース自動生成ツール", font=("Arial", 14, "bold")).pack(pady=10)
        ttk.Label(version_win, text="Version 1.0.0").pack(pady=5)
        ttk.Label(version_win, text="Created by FORUM8").pack(pady=5)

        frame = ttk.LabelFrame(version_win, text="更新履歴")
        frame.pack(fill="both", expand=True, padx=10, pady=10)
        history = tk.Text(frame, height=6, width=40,)
        history.pack(fill="both", expand=True)

        # 一旦編集可能にする
        history.config(state="normal")

        # 更新履歴を書き込む
        history.insert("end",
        "Version 1.0.0 リリース\n"
        "- 初版作成\n"
)
        
        history.config(state="disabled")
        history.pack(fill="both", expand=True)
       


#メイン
if __name__ == "__main__":
    root = tk.Tk()
    app = TestCaseGeneratorGUI(root)
    root.mainloop()