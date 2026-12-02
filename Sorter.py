import json
import os
import sys
import webbrowser
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from openai import OpenAI
from pypdf import PdfReader

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

OUTPUT_DIR = "pobrane_pdfy"
TXT_FILE = "linki.txt"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
REQUIREMENTS_FILE = os.path.join(APP_DIR, "wymagania.txt")
PREFERENCES_FILE = os.path.join(APP_DIR, "preferencje.txt")

load_dotenv(os.path.join(APP_DIR, ".env"))


def load_saved_text(path):
    try:
        with open(path, "r", encoding="utf-8") as file:
            return file.read()
    except FileNotFoundError:
        return ""


def save_text_file(path, text):
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)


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
        import time
        import requests

        time.sleep(1)
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        res = requests.get(url, headers=headers, timeout=15)
        if res.status_code != 200:
            return ""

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
Jesteś rygorystycznym rekruterem i analitykiem ofert pracy. 
Oceń poniższą ofertę na podstawie kryteriów użytkownika.

--- WYMOGI OBOWIĄZKOWE (MUST-HAVE) ---
{requirements}

--- ZALETY (NICE-TO-HAVE) ---
{preferences}

--- TREŚĆ OFERTY ---
{offer_text_clean}

ZASADY OCENY:
1. ZASADA BEZWZGLĘDNA: Przeanalizuj po kolei WYMOGI OBOWIĄZKOWE. Jeśli oferta NIE SPEŁNIA chociaż JEDNEGO wymogu obowiązkowego, ustaw wartość "score" na 0 (słownie: ZERO PROCENT).
2. Jeśli WSZYSTKIE wymogi obowiązkowe są spełnione: przyznaj punktację od 1 do 100 procent ("score") na podstawie tego, ile i jak ważne ZALETY zostały spełnione w ofercie.
3. Pole "score" MUSI być liczbą całkowitą od 0 do 100, bez znaku %, tekstu, wartości null ani innych znaków. Gdy nie da się ustalić oceny, zwróć 0.

Odpowiedz WYŁĄCZNIE poprawnym obiektem JSON o następującej strukturze:
{{
    "title": "Tytuł oferty lub nazwa stanowiska",
    "score": 85,
    "must_haves_met": "TAK (jeśli spełnione wszystkie) lub NIE (wskazać którego wymogu brakuje)",
    "summary": "Podsumowanie w 2-3 zdaniach (dlaczego przyznano taki wynik % oraz jakie zalety/wymogi zostały wykryte)"
}}
"""
    try:
        response = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0.1,
        )
        result = json.loads(response.choices[0].message.content)
        score = result.get("score")
        if isinstance(score, bool):
            score = 0
        else:
            try:
                score = int(float(str(score).strip().replace("%", "")))
            except (TypeError, ValueError, OverflowError):
                score = 0
        result["score"] = max(0, min(score, 100))
        return result
    except Exception as e:
        return {
            "title": "Błąd analizy",
            "score": 0,
            "must_haves_met": "Błąd API",
            "summary": f"Błąd komunikacji z Groq API: {e}",
        }


class WorkerThread(QThread):
    progress = Signal(int, int, str)
    offer_processed = Signal(dict)
    finished_all = Signal()

    def __init__(self, requirements, preferences, api_key):
        super().__init__()
        self.requirements = requirements
        self.preferences = preferences
        self.api_key = api_key

    def run(self):
        client = OpenAI(
            base_url="https://api.groq.com/openai/v1",
            api_key=self.api_key,
        )

        tasks = []

        if os.path.exists(OUTPUT_DIR):
            for f in os.listdir(OUTPUT_DIR):
                if f.endswith(".pdf"):
                    tasks.append(
                        {"type": "pdf", "path": os.path.join(OUTPUT_DIR, f)}
                    )

        if os.path.exists(TXT_FILE):
            with open(TXT_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    url = line.strip()
                    if url:
                        tasks.append({"type": "url", "path": url})

        total = len(tasks)

        if total == 0:
            self.progress.emit(0, 0, "Brak ofert do analizy!")
            self.finished_all.emit()
            return

        for idx, task in enumerate(tasks, start=1):
            if task["type"] == "pdf":
                text = extract_text_from_pdf(task["path"])
                source_name = os.path.basename(task["path"])
            else:
                text = extract_text_from_url(task["path"])
                source_name = task["path"]

            self.progress.emit(idx, total, f"Analizowanie: {source_name}")

            if not text:
                eval_res = {
                    "title": source_name,
                    "score": 0,
                    "must_haves_met": "Brak tekstu",
                    "summary": "Nie udało się pobrać tekstu ze źródła.",
                }
            else:
                eval_res = evaluate_offer_with_ai(
                    client, text, self.requirements, self.preferences
                )

            eval_res["source_type"] = task["type"]
            eval_res["path"] = task["path"]
            eval_res["source_name"] = source_name

            self.offer_processed.emit(eval_res)

        self.finished_all.emit()


class MainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Sorter ofert pracy")
        self.resize(1120, 760)
        self.setStyleSheet(
            """
            QWidget {
                color: #1e293b;
                font-family: "Segoe UI";
                font-size: 10pt;
            }
            QMainWindow {
                background: #f3f6fb;
            }
            QLabel#appTitle {
                color: #172554;
                font-size: 22pt;
                font-weight: 700;
            }
            QLabel#appSubtitle {
                color: #64748b;
                font-size: 10pt;
            }
            QLabel#sectionDescription {
                color: #475569;
                padding: 2px 2px 6px;
            }
            QTabWidget::pane {
                background: #ffffff;
                border: 1px solid #dce4f0;
                border-radius: 12px;
                top: -1px;
            }
            QTabBar::tab {
                background: transparent;
                color: #64748b;
                border: none;
                border-bottom: 3px solid transparent;
                padding: 12px 16px;
                margin-right: 5px;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                color: #315fea;
                border-bottom-color: #315fea;
            }
            QTabBar::tab:hover:!selected {
                color: #334155;
                background: #e9eef7;
                border-top-left-radius: 7px;
                border-top-right-radius: 7px;
            }
            QTextEdit {
                background: #ffffff;
                border: 1px solid #d7e0ed;
                border-radius: 9px;
                padding: 10px;
                selection-background-color: #cddaff;
            }
            QTextEdit:focus {
                border: 1px solid #6688f5;
            }
            QPushButton#primaryButton {
                color: #ffffff;
                background: #315fea;
                border: none;
                border-radius: 9px;
                padding: 10px 16px;
                font-weight: 700;
            }
            QPushButton#primaryButton:hover {
                background: #254ed0;
            }
            QPushButton#primaryButton:pressed {
                background: #1e40af;
            }
            QPushButton#primaryButton:disabled {
                color: #e2e8f0;
                background: #94a3b8;
            }
            QProgressBar {
                color: #334155;
                background: #e8edf5;
                border: none;
                border-radius: 8px;
                min-height: 18px;
                text-align: center;
                font-weight: 600;
            }
            QProgressBar::chunk {
                background: #315fea;
                border-radius: 8px;
            }
            QLabel#statusLabel {
                color: #334155;
                background: #e8edf5;
                border-radius: 8px;
                padding: 7px 10px;
            }
            QTableWidget {
                background: #ffffff;
                alternate-background-color: #f8fafd;
                border: 1px solid #dce4f0;
                border-radius: 9px;
                gridline-color: #edf1f7;
                selection-background-color: #e5ecff;
                selection-color: #1e293b;
            }
            QTableWidget::item {
                padding: 8px;
                border-bottom: 1px solid #edf1f7;
            }
            QHeaderView::section {
                color: #475569;
                background: #f8fafd;
                border: none;
                border-bottom: 1px solid #dce4f0;
                padding: 10px 8px;
                font-weight: 700;
            }
            """
        )

        self.offers_data = []

        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        main_layout = QVBoxLayout(main_widget)
        main_layout.setContentsMargins(22, 18, 22, 20)
        main_layout.setSpacing(14)

        header_layout = QVBoxLayout()
        header_layout.setSpacing(2)
        title = QLabel("Sorter ofert pracy")
        title.setObjectName("appTitle")
        subtitle = QLabel("Analizuj oferty i wybieraj te najlepiej dopasowane.")
        subtitle.setObjectName("appSubtitle")
        header_layout.addWidget(title)
        header_layout.addWidget(subtitle)
        main_layout.addLayout(header_layout)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        self.tab_reqs = QWidget()
        reqs_layout = QVBoxLayout(self.tab_reqs)
        reqs_layout.setContentsMargins(16, 16, 16, 16)
        reqs_layout.setSpacing(12)
        lbl_reqs_info = QLabel(
            "<b>Wpisz wymogi obowiązkowe (Must-Have).</b><br>"
            "<i>Niedopełnienie któregokolwiek z tych punktów skutkuje wartością 0% dla oferty.</i>"
        )
        lbl_reqs_info.setObjectName("sectionDescription")
        reqs_layout.addWidget(lbl_reqs_info)
        self.txt_requirements = QTextEdit()
        self.txt_requirements.setPlainText(load_saved_text(REQUIREMENTS_FILE))
        self.txt_requirements.setPlaceholderText(
            "- Znajomość języka polskiego lub angielskiego\n"
            "- Praca w Poznaniu lub 100% zdalnie\n"
            "- Min. 1/2 etatu\n"
            "- Znajomość Pythona / SQL"
        )
        reqs_layout.addWidget(self.txt_requirements)
        self.tabs.addTab(self.tab_reqs, "1. Wymogi (Obowiązkowe)")

        self.tab_prefs = QWidget()
        prefs_layout = QVBoxLayout(self.tab_prefs)
        prefs_layout.setContentsMargins(16, 16, 16, 16)
        prefs_layout.setSpacing(12)
        lbl_prefs_info = QLabel(
            "<b>Wpisz preferencje/zalety (Nice-to-Have).</b><br>"
            "<i>Na podstawie poniższych punktów oferta spełniająca wymogi otrzyma ocenę od 1% do 100%.</i>"
        )
        lbl_prefs_info.setObjectName("sectionDescription")
        prefs_layout.addWidget(lbl_prefs_info)
        self.txt_preferences = QTextEdit()
        self.txt_preferences.setPlainText(load_saved_text(PREFERENCES_FILE))
        self.txt_preferences.setPlaceholderText(
            "- Praca w trybie hybrydowym / zdalnym\n"
            "- Podane widełki płacowe\n"
            "- Pakiet medyczny i karta sportowa\n"
            "- Możliwość rozwoju w obszarze Data Science"
        )
        prefs_layout.addWidget(self.txt_preferences)
        self.tabs.addTab(self.tab_prefs, "2. Zalety (Punktowane)")

        self.tab_results = QWidget()
        results_layout = QVBoxLayout(self.tab_results)
        results_layout.setContentsMargins(16, 16, 16, 16)
        results_layout.setSpacing(12)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(12)
        self.btn_start = QPushButton("Rozpocznij analizę ofert")
        self.btn_start.setObjectName("primaryButton")
        self.btn_start.setMinimumHeight(42)
        self.btn_start.clicked.connect(self.start_analysis)
        top_bar.addWidget(self.btn_start)

        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        top_bar.addWidget(self.progress_bar, 1)

        self.lbl_status = QLabel("Gotowy")
        self.lbl_status.setObjectName("statusLabel")
        top_bar.addWidget(self.lbl_status)
        results_layout.addLayout(top_bar)

        self.txt_requirements.textChanged.connect(self.save_criteria)
        self.txt_preferences.textChanged.connect(self.save_criteria)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            ["Dopasowanie (%)", "Tytuł / Zródło", "Wymogi spełnione?", "Typ"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Interactive
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.setColumnWidth(2, 260)
        self.table.itemSelectionChanged.connect(self.show_details)
        self.table.doubleClicked.connect(self.open_source)
        results_layout.addWidget(self.table)

        self.details_text = QTextEdit()
        self.details_text.setReadOnly(True)
        self.details_text.setPlaceholderText(
            "Wybierz ofertę z tabeli, aby zobaczyć podsumowanie oceny..."
        )
        self.details_text.setMaximumHeight(160)
        results_layout.addWidget(self.details_text)

        self.tabs.addTab(self.tab_results, "3. Wyniki i Analiza")

        main_layout.addWidget(self.tabs)

    def save_criteria(self):
        try:
            save_text_file(
                REQUIREMENTS_FILE, self.txt_requirements.toPlainText()
            )
            save_text_file(
                PREFERENCES_FILE, self.txt_preferences.toPlainText()
            )
        except OSError as error:
            self.lbl_status.setText(f"Błąd zapisu kryteriów: {error}")

    def start_analysis(self):
        reqs = self.txt_requirements.toPlainText().strip()
        prefs = self.txt_preferences.toPlainText().strip()

        if not reqs:
            self.lbl_status.setText("Wpisz przynajmniej jeden wymóg!")
            self.tabs.setCurrentIndex(0)
            return

        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            self.lbl_status.setText(
                "Brak GROQ_API_KEY. Uzupełnij plik .env obok Sorter.py."
            )
            return

        self.btn_start.setEnabled(False)
        self.table.setRowCount(0)
        self.offers_data.clear()
        self.tabs.setCurrentIndex(2)  

        self.worker = WorkerThread(reqs, prefs, api_key)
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
            score = item.get("score", 0)
            score_item = QTableWidgetItem(f"{score}%")

            if score == 0:
                score_item.setToolTip("Oferta odrzucona (brak wymogu)")

            title_item = QTableWidgetItem(
                item.get("title", item["source_name"])
            )
            reqs_item = QTableWidgetItem(str(item.get("must_haves_met", "-")))
            type_item = QTableWidgetItem(item.get("source_type", "").upper())

            self.table.setItem(row, 0, score_item)
            self.table.setItem(row, 1, title_item)
            self.table.setItem(row, 2, reqs_item)
            self.table.setItem(row, 3, type_item)
        self.table.resizeRowsToContents()

    def show_details(self):
        selected_rows = self.table.selectedIndexes()
        if not selected_rows:
            return
        row = selected_rows[0].row()
        offer = self.offers_data[row]

        details = f"<b>{offer.get('title')}</b> (Ocena dopasowania: {offer.get('score')}%)<br>"
        details += (
            f"<b>Wymogi obowiązkowe:</b> {offer.get('must_haves_met')}<br><br>"
        )
        details += f"<b>Uzasadnienie AI:</b><br>{offer.get('summary')}<br><br>"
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
