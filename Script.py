from datetime import datetime
import hashlib
import os
import re
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

URL = "https://ue.poznan.pl/studenci/biuro-karier-i-absolwentow/#oferty"
OUTPUT_DIR = "pobrane_pdfy"
TXT_FILE = "linki.txt"

os.makedirs(OUTPUT_DIR, exist_ok=True)

headers = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    )
}


def clean_expired_files(folder_path):
    today = datetime.now().date()
    deleted_count = 0

    for filename in os.listdir(folder_path):
        match = re.match(r"^EXP_(\d{4}-\d{2}-\d{2})_", filename)
        if match:
            expire_date_str = match.group(1)
            try:
                expire_date = datetime.strptime(
                    expire_date_str, "%Y-%m-%d"
                ).date()
                if today > expire_date:
                    filepath = os.path.join(folder_path, filename)
                    os.remove(filepath)
                    print(
                        f"Usunięto wygasłą ofertę: {filename} (wygasła: {expire_date_str})"
                    )
                    deleted_count += 1
            except ValueError:
                continue
            except OSError as e:
                print(f"Błąd podczas usuwania pliku {filename}: {e}")

    if deleted_count == 0:
        print("Brak wygasłych plików do usunięcia.")


print("Sprawdzanie i czyszczenie przestarzałych plików")
clean_expired_files(OUTPUT_DIR)
print("\n")


try:
    response = requests.get(URL, headers=headers, timeout=15)
    response.raise_for_status()
except requests.RequestException as e:
    print(f"Błąd podczas pobierania strony z ofertami: {e}")
    exit(1)

soup = BeautifulSoup(response.text, "html.parser")
job_section = soup.find("section", id="oferty")

if not job_section:
    print("Nie znaleziono sekcji id='oferty'.")
    exit()

pdf_tasks = []
external_links = []

for item in job_section.select("li.offersList__item"):
    title_elem = item.select_one(".offersList__title")
    title_text = title_elem.get_text(strip=True) if title_elem else "Oferta"

    expire_elem = item.select_one(".offersList__expire")
    expire_date_formatted = None

    if expire_elem:
        date_match = re.search(r"(\d{2}\.\d{2}\.\d{4})", expire_elem.get_text())
        if date_match:
            raw_date_str = date_match.group(1)
            try:
                parsed_date = datetime.strptime(raw_date_str, "%d.%m.%Y").date()
                expire_date_formatted = parsed_date.strftime("%Y-%m-%d")
            except ValueError:
                pass

    pdf_link = item.select_one('a.downloadButton, a[href*="/pobierz/"]')

    if pdf_link and pdf_link.get("href"):
        full_url = urljoin(URL, pdf_link["href"])
        pdf_tasks.append(
            {
                "title": title_text,
                "url": full_url,
                "expire_date": expire_date_formatted,
            }
        )
    else:
        external_link = item.select_one("a.offersList__button")
        if external_link and external_link.get("href"):
            external_links.append(urljoin(URL, external_link["href"]))

unique_links = list(dict.fromkeys(external_links))
with open(TXT_FILE, "w", encoding="utf-8") as f:
    for link in unique_links:
        f.write(f"{link}\n")

print(f"Zapisano {len(unique_links)} zewnętrznych linków w pliku '{TXT_FILE}'.")

for idx, task in enumerate(pdf_tasks, start=1):
    url = task["url"]
    title = task["title"]
    exp_date = task["expire_date"] or "2099-12-31"

    safe_title = re.sub(r'[\\/*?:"<>|]', "", title).replace(" ", "_")
    url_hash = hashlib.md5(url.encode()).hexdigest()[:6]
    filename = f"EXP_{exp_date}_{safe_title}_{url_hash}.pdf"
    filepath = os.path.join(OUTPUT_DIR, filename)

    if os.path.exists(filepath):
        print(f"Plik już istnieje: {filename}")
        continue

    try:
        with requests.get(url, headers=headers, stream=True, timeout=30) as res:
            res.raise_for_status()
            with open(filepath, "wb") as f:
                for chunk in res.iter_content(chunk_size=8192):
                    f.write(chunk)
            print(f"✓ [{idx}/{len(pdf_tasks)}] Pobrano: {filename}")
    except requests.RequestException as e:
        print(f"Błąd podczas pobierania {url}: {e}")