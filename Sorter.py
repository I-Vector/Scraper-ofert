import json
import os
import sys
import webbrowser
from bs4 import BeautifulSoup
from openai import OpenAI
from pypdf import PdfReader
from dotenv import load_dotenv

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QProgressBar,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
OUTPUT_DIR = "pobrane_pdfy"


def load_text_file(filepath):
    if os.path.exists(filepath):
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def extract_text_from_pdf(pdf_path):
    try:
        reader = PdfReader(pdf_path)
        text = ""
        for page in reader.pages:
            t = page.extract_text()
            if t:
                text += t + "\n"
        return text.strip()
    except Exception as e:
        print(f"Błąd odczytu PDF {pdf_path}: {e}")
        return ""


def extract_text_from_url(url):
    try:
        import requests

        res = requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
            },
            timeout=10,
        )
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")

        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        return soup.get_text(separator=" ", strip=True)
    except Exception as e:
        print(f"Błąd pobierania URL {url}: {e}")
        return ""


def evaluate_offer_with_ai(client, offer_text, requirements, preferences):
    offer_text_clean = (
        offer_text[:4000].encode("utf-8", "ignore").decode("utf-8")
    )

    prompt = f"""
Przeanalizuj poniższą ofertę pracy na podstawie wymagań obowiązkowych oraz preferencji.

--- WYMAGANIA OBOWIĄZKOWE ---
{requirements}

--- PREFERENCJE (MILE WIDZIANE) ---
{preferences}

--- TREŚĆ OFERTY ---
{offer_text_clean}

Odpowiedz WYŁĄCZNIE poprawnym obiektem JSON o następującej strukturze:
{{
    "title": "Tytuł oferty lub nazwa stanowiska",
    "score": 85,
    "must_haves_met": "Krótkie opisanie które wymagania obowiązkowe są spełnione",
    "summary": "Podsumowanie w 2-3 zdaniach (zalety, wady, kluczowe technologie)"
}}
"""
    try:
        response = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0.2,
        )
        result = json.loads(response.choices[0].message.content)
        return result
    except Exception as e:
        return {
            "title": "Błąd analizy",
            "score": 0,
            "must_haves_met": "Brak",
            "summary": f"Błąd komunikacji z Groq API: {e}",
        }


class WorkerThread(QThread):
    progress = Signal(int, int, str)
    offer_processed = Signal(dict)
    finished_all = Signal()

    def run(self):
        client = OpenAI(
            base_url="https://api.groq.com/openai/v1",
            api_key=os.environ["GROQ_API_KEY"],
        )
        reqs = load_text_file("wymagania.txt")
        prefs = load_text_file("preferencje.txt")

        tasks = []

        if os.path.exists(OUTPUT_DIR):
            for f in os.listdir(OUTPUT_DIR):
                if f.endswith(".pdf"):
                    tasks.append(
                        {"type": "pdf", "path": os.path.join(OUTPUT_DIR, f)}
                    )

        total = len(tasks)

        for idx, task in enumerate(tasks, start=1):
            if task["type"] == "pdf":
                text = extract_text_from_pdf(task["path"])
                source_name = os.path.basename(task["path"])
            else:
                text = extract_text_from_url(task["path"])
                source_name = task["path"]

            self.progress.emit(idx, total, f"Analizowanie: {source_name}")

            if not text:
                continue

            eval_res = evaluate_offer_with_ai(client, text, reqs, prefs)
            eval_res["source_type"] = task["type"]
            eval_res["path"] = task["path"]
            eval_res["source_name"] = source_name

            self.offer_processed.emit(eval_res)

        self.finished_all.emit()


class MainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Sorter Oferty Pracy AI")
        self.resize(1000, 650)

        self.offers_data = []

        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        layout = QVBoxLayout(main_widget)

        top_bar = QHBoxLayout()
        self.btn_start = QPushButton("Rozpocznij analizę ofert")
        self.btn_start.clicked.connect(self.start_analysis)
        top_bar.addWidget(self.btn_start)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        top_bar.addWidget(self.progress_bar)

        self.lbl_status = QLabel("Gotowy")
        top_bar.addWidget(self.lbl_status)
        layout.addLayout(top_bar)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            ["Dopasowanie (%)", "Tytuł / Zródło", "Wymagania", "Typ"]
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch
        )
        self.table.itemSelectionChanged.connect(self.show_details)
        self.table.doubleClicked.connect(self.open_source)
        layout.addWidget(self.table)

        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setPlaceholderText(
            "Wybierz ofertę z tabeli, aby zobaczyć podsumowanie AI...\n(Kliknij dwukrotnie w wiersz, aby otworzyć plik/stronę)"
        )
        self.details_text.setMaximumHeight(150)
        layout.addWidget(self.details_text)

    def start_analysis(self):
        if not os.environ.get("GROQ_API_KEY"):
            QMessageBox.warning(
                self,
                "Brak klucza API",
                "Uzupełnij GROQ_API_KEY w lokalnym pliku .env.",
            )
            return

        self.btn_start.setEnabled(False)
        self.table.setRowCount(0)
        self.offers_data.clear()

        self.worker = WorkerThread()
        self.worker.progress.connect(self.update_progress)
        self.worker.offer_processed.connect(self.add_offer_to_table)
        self.worker.finished_all.connect(self.analysis_finished)
        self.worker.start()

    def update_progress(self, current, total, status):
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)
        self.lbl_status.setText(status)

    def add_offer_to_table(self, offer):
        self.offers_data.append(offer)

        self.offers_data.sort(key=lambda x: x.get("score", 0), reverse=True)

        self.table.setRowCount(len(self.offers_data))
        for row, item in enumerate(self.offers_data):
            score_item = QTableWidgetItem(f"{item.get('score', 0)}%")
            title_item = QTableWidgetItem(
                item.get("title", item["source_name"])
            )
            reqs_item = QTableWidgetItem(item.get("must_haves_met", "-"))
            type_item = QTableWidgetItem(item.get("source_type", "").upper())

            self.table.setItem(row, 0, score_item)
            self.table.setItem(row, 1, title_item)
            self.table.setItem(row, 2, reqs_item)
            self.table.setItem(row, 3, type_item)

    def show_details(self):
        selected_rows = self.table.selectedIndexes()
        if not selected_rows:
            return
        row = selected_rows[0].row()
        offer = self.offers_data[row]

        details = f"<b>{offer.get('title')}</b> (Dopasowanie: {offer.get('score')}%)<br>"
        details += f"<b>Zgodność z wymaganiami:</b> {offer.get('must_haves_met')}<br><br>"
        details += f"<b>Podsumowanie AI:</b><br>{offer.get('summary')}<br><br>"
        details += f"<i>Ścieżka/URL: {offer.get('path')}</i>"
        self.details_text.setHtml(details)

    def open_source(self):
        selected_rows = self.table.selectedIndexes()
        if not selected_rows:
            return
        row = selected_rows[0].row()
        offer = self.offers_data[row]
        path = offer["path"]

        if offer["source_type"] == "url":
            webbrowser.open(path)
        else:
            os.startfile(os.path.abspath(path))

    def analysis_finished(self):
        self.btn_start.setEnabled(True)
        self.lbl_status.setText("Zakończono analizę!")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())