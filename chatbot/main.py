import os
import re
import unicodedata
from flask import Flask, render_template, request, jsonify, session

# ============================================================
# KONFIGURACJA
# ============================================================

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get(
        "CHATBOT_SECRET_KEY",
        "dev-only-change-this-secret-before-deployment"
    ),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=16 * 1024,
    PERMANENT_SESSION_LIFETIME=1800,
)

MAX_MESSAGE_LENGTH = 2000


# ============================================================
# NORMALIZACJA POLSKIEGO TEKSTU
# Ważne: znak ł nie rozkłada się przez NFD, więc mapujemy go osobno.
# ============================================================

_TRANSLATION = str.maketrans({"ł": "l", "Ł": "l"})


def normalizuj(tekst):
    if not isinstance(tekst, str):
        return ""

    tekst = tekst.translate(_TRANSLATION).lower().strip()
    tekst = unicodedata.normalize("NFKD", tekst)
    tekst = "".join(
        znak for znak in tekst
        if not unicodedata.combining(znak)
    )
    tekst = re.sub(r"[^a-z0-9@.+_-]+", " ", tekst)
    tekst = re.sub(r"\s+", " ", tekst).strip()
    return tekst


def tokeny(tekst):
    return normalizuj(tekst).split()


def fraza_w_tekscie(tekst, fraza):
    """Dopasowuje całe słowa, a nie przypadkowy fragment wyrazu."""
    tekst_n = normalizuj(tekst)
    fraza_n = normalizuj(fraza)
    if not tekst_n or not fraza_n:
        return False
    return re.search(
        r"(?<!\w)" + re.escape(fraza_n) + r"(?!\w)",
        tekst_n
    ) is not None


def odleglosc_jednej_literowej_zmiany(a, b):
    """Szybkie sprawdzenie, czy słowa różnią się maksymalnie o 1 znak."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False

    # Jedna przestawiona para sąsiednich liter, np. "przeyslka".
    if len(a) == len(b):
        rozne = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        if (
            len(rozne) == 2
            and rozne[1] == rozne[0] + 1
            and a[rozne[0]] == b[rozne[1]]
            and a[rozne[1]] == b[rozne[0]]
        ):
            return True

    i = j = zmiany = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
            continue
        zmiany += 1
        if zmiany > 1:
            return False
        if len(a) > len(b):
            i += 1
        elif len(b) > len(a):
            j += 1
        else:
            i += 1
            j += 1

    if i < len(a) or j < len(b):
        zmiany += 1
    return zmiany <= 1


# ============================================================
# SŁOWNIK INTENCJI
# Każda kategoria zawiera mocne frazy i rdzenie słów.
# Rdzeń zakończony * obejmuje odmiany, np. reklamac*.
# ============================================================

INTENCJE = {
    "reklamacja": {
        "frazy": [
            "zlozyc reklamacje", "jak zglosic reklamacje",
            "chce zlozyc reklamacje", "chce reklamowac produkt",
            "produkt jest uszkodzony", "produkt jest zepsuty",
            "towar jest wadliwy", "przyszedl zepsuty produkt",
            "otrzymalem uszkodzony produkt", "otrzymalam uszkodzony produkt",
            "produkt nie dziala", "towar nie dziala",
            "chce zlozyc zgloszenie reklamacyjne"
        ],
        "rdzenie": [
            "reklamac*", "reklamuj*", "uszkodz*", "zepsut*",
            "wadliw*", "usterk*", "niesprawn*", "rozwalon*",
            "popsut*", "nie_dziala"
        ],
        "odpowiedz": (
            "Przykro mi, że produkt sprawia problem. Możesz zgłosić "
            "reklamację z tytułu niezgodności towaru z umową. Opisz, "
            "co jest nie tak, i przygotuj numer zamówienia. "
            "Czy masz już numer zamówienia?"
        ),
        "oczekuj_numeru": True,
    },
    "przesylka": {
        "frazy": [
            "gdzie jest moja paczka", "gdzie moja paczka",
            "gdzie jest moja przesylka", "gdzie moja przesylka",
            "kiedy przyjdzie moja paczka", "kiedy dostane paczke",
            "kiedy dojdzie przesylka", "moja paczka nie przyszla",
            "nie dostalem paczki", "nie dostalam paczki",
            "chce sledzic paczke", "status mojej przesylki",
            "numer listu przewozowego", "paczka jeszcze nie przyszla"
        ],
        "rdzenie": [
            "paczk*", "przesylk*", "kurier*", "tracking",
            "sledz*", "list_przewozow*", "nadani*"
        ],
        "odpowiedz": (
            "Pomogę w sprawie przesyłki. Podaj numer zamówienia "
            "albo numer przesyłki. Ważne: ta wersja asystenta nie jest "
            "jeszcze połączona z systemem sklepu ani firmą kurierską, "
            "więc nie może sprawdzić rzeczywistej lokalizacji paczki."
        ),
        "oczekuj_numeru": True,
    },
    "platnosc": {
        "frazy": [
            "pieniadze zeszly z konta", "pieniadze zostaly pobrane",
            "pobrali mi pieniadze", "pobrali mi kase",
            "platnosc nie przeszla", "platnosc nie dziala",
            "nie moge zaplacic", "zamowienie nie zostalo oplacone",
            "pobrali pieniadze a zamowienia nie ma",
            "hajs pobralo a zamowienia nie ma",
            "zaplacilem ale nie mam zamowienia",
            "zaplacilam ale nie mam zamowienia"
        ],
        "rdzenie": [
            "platn*", "blik", "przelew*", "kart*", "zaplac*",
            "pobran*", "obciaz*", "hajs", "pieniadz*", "bank*"
        ],
        "odpowiedz": (
            "Pomogę w sprawie płatności. Jeśli pieniądze zostały pobrane, "
            "ale zamówienia nie widać, zachowaj potwierdzenie płatności. "
            "Podaj numer zamówienia, jeśli go masz. Nie mam jeszcze "
            "dostępu do systemu płatności sklepu, więc nie sprawdzę "
            "samodzielnie transakcji."
        ),
        "oczekuj_numeru": True,
    },
    "zwrot": {
        "frazy": [
            "chce zwrocic produkt", "chce oddac towar",
            "jak zrobic zwrot", "jak zwrocic zamowienie",
            "chce odzyskac pieniadze", "chce odzyskac kase",
            "chce oddac zakup", "nie chce tego produktu",
            "odstapic od umowy", "odeslac zakupiony produkt"
        ],
        "rdzenie": [
            "zwrot*", "odesl*", "oddac", "oddam", "odstap*",
            "odzysk*", "zwroc*"
        ],
        "odpowiedz": (
            "Przy zakupie internetowym konsument co do zasady ma 14 dni "
            "od otrzymania towaru na odstąpienie od umowy. Są ustawowe "
            "wyjątki. Sprawdź regulamin sklepu i instrukcję zwrotu. "
            "Czy chcesz wiedzieć, jak rozpocząć zwrot?"
        ),
        "oczekuj_numeru": False,
    },
    "anulowanie": {
        "frazy": [
            "chce anulowac zamowienie", "anulujcie moje zamowienie",
            "chce zrezygnowac z zakupu", "nie chce juz tego zamowienia",
            "czy moge cofnac zamowienie", "prosze anulowac zakup"
        ],
        "rdzenie": [
            "anul*", "rezygn*", "cofn*", "wycofac"
        ],
        "odpowiedz": (
            "Jeśli chcesz anulować zamówienie, skontaktuj się jak "
            "najszybciej z obsługą sklepu. Możliwość anulowania zależy "
            "od etapu realizacji. Przygotuj numer zamówienia."
        ),
        "oczekuj_numeru": True,
    },
    "zamowienie": {
        "frazy": [
            "moje zamowienie", "status zamowienia",
            "co z moim zamowieniem", "nie mam potwierdzenia zamowienia",
            "nie dostalem potwierdzenia", "nie dostalam potwierdzenia",
            "zlozylem zamowienie", "zlozylam zamowienie",
            "czy zamowienie zostalo przyjete"
        ],
        "rdzenie": [
            "zamow*", "kupil*", "zakup*", "koszyk*", "potwierdzen*"
        ],
        "odpowiedz": (
            "Chętnie pomogę w sprawie zamówienia. Podaj jego numer. "
            "Ta wersja asystenta nie ma jeszcze połączenia z bazą "
            "zamówień, więc nie może sprawdzić jego statusu."
        ),
        "oczekuj_numeru": True,
    },
    "dostawa": {
        "frazy": [
            "ile kosztuje dostawa", "jaki jest koszt dostawy",
            "jak dlugo trwa dostawa", "ile trwa wysylka",
            "kiedy wyslecie zamowienie", "jakie sa metody dostawy",
            "czy dostarczacie do domu", "czy wysylacie za granice"
        ],
        "rdzenie": [
            "dostaw*", "wysyl*", "wysylk*", "paczkomat*",
            "odbior*", "kurier*"
        ],
        "odpowiedz": (
            "Informacje o metodach, kosztach i czasie dostawy powinny "
            "znajdować się w zakładce Dostawa. Dokładny termin zależy "
            "od produktu i wybranej metody."
        ),
        "oczekuj_numeru": False,
    },
    "faktura": {
        "frazy": [
            "chce fakture", "potrzebuje faktury",
            "jak otrzymac fakture", "faktura na firme",
            "prosze o fakture", "faktura vat"
        ],
        "rdzenie": ["faktur*", "paragon*", "nip", "rachunek*"],
        "odpowiedz": (
            "W sprawie faktury przygotuj numer zamówienia i dane "
            "do faktury. Szczegóły wystawiania dokumentów powinny "
            "znajdować się w regulaminie lub zakładce Kontakt."
        ),
        "oczekuj_numeru": True,
    },
    "konto": {
        "frazy": [
            "nie moge sie zalogowac", "nie pamietam hasla",
            "zapomnialem hasla", "zapomnialam hasla",
            "nie moge zalozyc konta", "jak usunac konto",
            "nie moge wejsc na konto"
        ],
        "rdzenie": [
            "logow*", "zalog*", "hasl*", "kont*",
            "rejestr*", "reset*"
        ],
        "odpowiedz": (
            "Jeśli masz problem z logowaniem, skorzystaj z opcji "
            "przypomnienia hasła na stronie logowania. Jeśli problem "
            "nie ustąpi, skontaktuj się z obsługą sklepu."
        ),
        "oczekuj_numeru": False,
    },
    "promocje": {
        "frazy": [
            "macie jakis kod rabatowy", "czy jest jakas promocja",
            "jak uzyskac rabat", "kod znizkowy",
            "chce kupic taniej", "czy sa jakies znizki"
        ],
        "rdzenie": [
            "promoc*", "rabat*", "znizk*", "kupon*",
            "kod_rabat*", "taniej"
        ],
        "odpowiedz": (
            "Aktualne promocje i kody rabatowe znajdziesz na stronie "
            "sklepu. Nie mam jeszcze dostępu do aktualnego systemu "
            "promocji, więc nie potwierdzę, który kod działa."
        ),
        "oczekuj_numeru": False,
    },
    "produkt": {
        "frazy": [
            "czy produkt jest dostepny", "czy macie na stanie",
            "czy jest w magazynie", "kiedy bedzie dostepny",
            "czy macie inny rozmiar", "czy jest inny kolor",
            "z czego jest wykonany produkt"
        ],
        "rdzenie": [
            "dostepn*", "magazyn*", "rozmiar*", "kolor*",
            "wariant*", "sklad*", "produkt*", "model*"
        ],
        "odpowiedz": (
            "Szczegóły, warianty i dostępność znajdziesz na karcie "
            "produktu. Nie mam jeszcze połączenia z magazynem sklepu, "
            "więc nie potwierdzę stanu na żywo."
        ),
        "oczekuj_numeru": False,
    },
    "gwarancja": {
        "frazy": [
            "ile trwa gwarancja", "jak dlugo jest gwarancja",
            "czy produkt ma gwarancje", "chce skorzystac z gwarancji"
        ],
        "rdzenie": ["gwaranc*", "serwis*", "napraw*"],
        "odpowiedz": (
            "Informacje o gwarancji znajdziesz w dokumentacji produktu. "
            "Gwarancja i reklamacja z tytułu niezgodności towaru z umową "
            "to dwie różne ścieżki."
        ),
        "oczekuj_numeru": False,
    },
    "kontakt": {
        "frazy": [
            "jak sie z wami skontaktowac", "podajcie numer telefonu",
            "jak napisac do sklepu", "gdzie znajde kontakt",
            "chce rozmawiac z czlowiekiem", "polacz mnie z konsultantem"
        ],
        "rdzenie": [
            "kontakt*", "telefon*", "email*", "mail*",
            "konsultant*", "obsluga*", "czlowiek*", "pracownik*"
        ],
        "odpowiedz": (
            "Dane kontaktowe powinny znajdować się w zakładce Kontakt. "
            "Ten demonstracyjny czat nie przekazuje jeszcze rozmowy "
            "do konsultanta."
        ),
        "oczekuj_numeru": False,
    },
    "godziny": {
        "frazy": [
            "w jakich godzinach pracujecie",
            "do ktorej jestescie otwarci",
            "kiedy jestescie dostepni", "czy sklep jest otwarty"
        ],
        "rdzenie": ["godzin*", "otwart*", "czyn*"],
        "odpowiedz": (
            "Godziny pracy sklepu lub obsługi klienta powinny być "
            "podane w zakładce Kontakt."
        ),
        "oczekuj_numeru": False,
    },
    "brak_towaru": {
        "frazy": [
            "brakuje produktu w paczce", "nie bylo produktu w paczce",
            "nie dostalem wszystkiego", "nie dostalam wszystkiego",
            "brakuje jednej rzeczy", "otrzymalem niekompletne zamowienie"
        ],
        "rdzenie": ["brakuj*", "niekomplet*", "niepel*"],
        "odpowiedz": (
            "Przykro mi, że zamówienie jest niekompletne. Przygotuj "
            "numer zamówienia i opisz, którego produktu brakuje. "
            "Ta wersja asystenta nie ma jeszcze dostępu do danych "
            "pakowania, ale może pomóc zebrać informacje do zgłoszenia."
        ),
        "oczekuj_numeru": True,
    },
    "zly_towar": {
        "frazy": [
            "dostalem zly produkt", "dostalam zly produkt",
            "przyslaliscie inny produkt", "to nie jest ten produkt",
            "otrzymalem inny rozmiar", "otrzymalam inny kolor"
        ],
        "rdzenie": ["pomyl*", "inny_produkt", "nie_ten"],
        "odpowiedz": (
            "Przykro mi, że otrzymałeś niewłaściwy produkt. Przygotuj "
            "numer zamówienia i zdjęcie otrzymanego towaru. Możesz "
            "zgłosić problem do obsługi sklepu."
        ),
        "oczekuj_numeru": True,
    },
}


# ============================================================
# DOPASOWYWANIE SŁÓW: RDZENIE, ODMIANY I PROSTE LITERÓWKI
# ============================================================

STOP_WORDS = {
    "a", "i", "oraz", "ale", "bo", "ze", "z", "do", "na", "w",
    "we", "o", "u", "od", "po", "za", "pod", "nad", "czy", "jak",
    "jest", "sa", "mi", "mnie", "mój", "moj", "moja", "moje", "ten",
    "ta", "to", "te", "prosze", "proszę", "dzień", "dzien", "dobry",
    "hej", "elo", "siema", "siemanko", "witam", "halo", "no", "kurde"
}


def rdzen_pasuje(wyraz, rdzen):
    ma_wildcard = rdzen.endswith("*")
    rdzen = normalizuj(rdzen[:-1] if ma_wildcard else rdzen)

    if ma_wildcard:
        if len(rdzen) < 3:
            return False
        if wyraz.startswith(rdzen):
            return True
        # Jedna literówka lub przestawienie liter w rdzeniu.
        if len(rdzen) >= 6 and len(wyraz) >= len(rdzen):
            return odleglosc_jednej_literowej_zmiany(
                wyraz[:len(rdzen)], rdzen
            )
        return False

    if wyraz == rdzen:
        return True
    if len(rdzen) >= 5 and wyraz.startswith(rdzen):
        return True
    if min(len(wyraz), len(rdzen)) >= 6:
        return odleglosc_jednej_literowej_zmiany(wyraz, rdzen)
    return False


def wynik_intencji(tekst, dane):
    slowa = tokeny(tekst)
    punkty = 0
    trafienia_fraz = 0
    trafienia_rdzeni = 0

    for fraza in dane["frazy"]:
        fraza_n = normalizuj(fraza)
        if fraza_n and fraza_n in normalizuj(tekst):
            # Frazy są mocniejszym sygnałem niż pojedyncze słowa.
            punkty += 8 + min(len(fraza_n.split()), 4)
            trafienia_fraz += 1

    for rdzen in dane["rdzenie"]:
        trafiony = False
        for slowo in slowa:
            if rdzen_pasuje(slowo, rdzen):
                trafiony = True
                break
        if trafiony:
            punkty += 2.5
            trafienia_rdzeni += 1

    return punkty, trafienia_fraz, trafienia_rdzeni


def rozpoznaj_intencje(tekst):
    wyniki = []
    for nazwa, dane in INTENCJE.items():
        punkty, frazy, rdzenie = wynik_intencji(tekst, dane)
        if punkty >= 2.5:
            wyniki.append({
                "nazwa": nazwa,
                "punkty": punkty,
                "frazy": frazy,
                "rdzenie": rdzenie,
            })

    if not wyniki:
        return None

    wyniki.sort(
        key=lambda x: (x["punkty"], x["frazy"], x["rdzenie"]),
        reverse=True
    )

    najlepszy = wyniki[0]

    # Pojedyncza mocna fraza rozstrzyga temat. Przy dwóch silnych,
    # podobnych intencjach pytamy klienta zamiast zgadywać.
    if len(wyniki) > 1:
        drugi = wyniki[1]
        oba_silne = (
            najlepszy["frazy"] > 0
            and drugi["frazy"] > 0
            and drugi["punkty"] >= najlepszy["punkty"] * 0.78
        )
        oba_wieloslowne = (
            najlepszy["rdzenie"] >= 2
            and drugi["rdzenie"] >= 2
            and drugi["punkty"] >= najlepszy["punkty"] * 0.90
        )
        if oba_silne or oba_wieloslowne:
            return "niejasne"

    return najlepszy["nazwa"]


# ============================================================
# ROZPOZNAWANIE NUMERU ZAMÓWIENIA
# ============================================================


def znajdz_numer_zamowienia(tekst):
    wzorce = [
        r"(?:zamowien\w*|numer|nr)\s*[:#-]?\s*([a-z0-9_-]{4,24})",
        r"#([a-z0-9_-]{4,24})",
    ]
    tekst_n = normalizuj(tekst)
    for wzorzec in wzorce:
        wynik = re.search(wzorzec, tekst_n, re.IGNORECASE)
        if wynik:
            wartosc = wynik.group(1).strip("_-")
            if any(znak.isdigit() for znak in wartosc):
                return wartosc.upper()
    # Gdy asystent wyraźnie czeka na numer, dopuszczamy sam numer.
    kandydaci = re.findall(r"(?<!\w)[a-z0-9_-]{4,24}(?!\w)", tekst_n)
    for kandydat in kandydaci:
        if any(znak.isdigit() for znak in kandydat):
            return kandydat.upper()
    return None


def odpowiedz_na_numer(numer):
    session.pop("oczekiwanie", None)
    return (
        f"Dziękuję, odczytałem numer {numer}. "
        "Nie mogę jeszcze sprawdzić statusu zamówienia, ponieważ "
        "asystent nie jest podłączony do systemu sklepu."
    )


# ============================================================
# ROZMOWA I KONTEKST
# ============================================================

POWITANIA = {
    "czesc", "hej", "hejka", "siema", "siemanko", "elo", "witam",
    "halo", "dzien dobry", "dobry wieczor", "dobry"
}

POZEGNANIA = {
    "do widzenia", "na razie", "nara", "dobranoc", "zegnam",
    "dziekuje to wszystko", "koniec"
}

POTWIERDZENIA = {
    "tak", "tak prosze", "poprosze", "jasne", "oczywiscie",
    "dobrze", "zgadza sie", "dokladnie", "no tak"
}

ZAPRZECZENIA = {
    "nie", "nie dziekuje", "nie trzeba", "nie chce", "niewazne"
}


def odpowiedz(pytanie):
    tekst = normalizuj(pytanie)
    if not tekst:
        return "Napisz wiadomość, a postaram się pomóc."

    oczekiwanie = session.get("oczekiwanie")

    # Jeśli chatbot poprosił o numer zamówienia, rozpoznaj sam numer.
    if oczekiwanie == "numer_zamowienia":
        if tekst in {"nie mam", "nie mam numeru", "nie znam", "nie pamietam"}:
            session.pop("oczekiwanie", None)
            return (
                "Rozumiem. Spróbuj znaleźć numer w wiadomości e-mail "
                "z potwierdzeniem zakupu. Jeśli go nie masz, skontaktuj "
                "się z obsługą sklepu i podaj adres e-mail użyty przy zakupie."
            )
        numer = znajdz_numer_zamowienia(pytanie)
        if numer:
            return odpowiedz_na_numer(numer)

    # Wykrywanie pełnych numerów zapisanych w zdaniu.
    numer = znajdz_numer_zamowienia(pytanie)
    if numer and re.search(r"\b(nr|numer|zamowien)\b|#", tekst):
        return odpowiedz_na_numer(numer)

    if tekst in POWITANIA:
        session.pop("ostatnia_intencja", None)
        session.pop("oczekiwanie", None)
        return "Dzień dobry! W czym mogę Ci dzisiaj pomóc?"

    if tekst in POZEGNANIA:
        session.pop("ostatnia_intencja", None)
        session.pop("oczekiwanie", None)
        return "Dziękujemy za rozmowę. Zapraszamy ponownie!"

    if tekst in ZAPRZECZENIA:
        session.pop("oczekiwanie", None)
        session.pop("ostatnia_intencja", None)
        return "Rozumiem. Czy mogę pomóc Ci jeszcze w czymś?"

    if tekst in POTWIERDZENIA:
        ostatnia = session.get("ostatnia_intencja")
        if ostatnia == "reklamacja":
            return (
                "Przygotuj numer zamówienia, nazwę produktu i dokładny opis "
                "usterki. Pomocne mogą być też zdjęcia lub nagranie pokazujące "
                "problem. Zgłoszenie złóż kanałem wskazanym przez sklep."
            )
        if ostatnia == "zwrot":
            return (
                "Sprawdź regulamin sklepu i formularz zwrotu. Zwykle trzeba "
                "poinformować sprzedawcę o odstąpieniu od umowy, a następnie "
                "odesłać produkt zgodnie z instrukcją sklepu."
            )
        if ostatnia == "przesylka":
            session["oczekiwanie"] = "numer_zamowienia"
            return "Podaj proszę numer zamówienia lub numer przesyłki."
        return "Jasne. Napisz proszę, czego dokładnie potrzebujesz."

    intencja = rozpoznaj_intencje(pytanie)

    if intencja == "niejasne":
        return (
            "Twoja wiadomość może dotyczyć kilku spraw. Doprecyzuj proszę: "
            "chodzi o zamówienie, przesyłkę, płatność, zwrot czy reklamację?"
        )

    if intencja:
        session["ostatnia_intencja"] = intencja
        dane = INTENCJE[intencja]
        if dane.get("oczekuj_numeru"):
            session["oczekiwanie"] = "numer_zamowienia"
        else:
            session.pop("oczekiwanie", None)
        return dane["odpowiedz"]

    # Podziękowanie jako osobny przypadek.
    if any(fraza_w_tekscie(tekst, fraza) for fraza in ("dziekuje", "dzieki")):
        return "Nie ma za co! Czy mogę pomóc jeszcze w czymś?"

    # Bez zgadywania. Proszenie o doprecyzowanie jest lepsze niż zła odpowiedź.
    return (
        "Chcę dobrze zrozumieć Twoją sprawę. Napisz proszę trochę więcej "
        "albo wybierz temat: zamówienie, paczka, reklamacja, zwrot, "
        "płatność, dostawa, faktura, konto lub produkt."
    )


# ============================================================
# ROUTY FLASK
# ============================================================

@app.route("/")
def strona_glowna():
    return render_template("index.html")


@app.route("/chat", methods=["POST"])
def chat():
    dane = request.get_json(silent=True)
    if not isinstance(dane, dict):
        return jsonify({"odpowiedz": "Nieprawidłowe dane wiadomości."}), 400

    pytanie = dane.get("wiadomosc", "")
    if not isinstance(pytanie, str):
        return jsonify({"odpowiedz": "Wiadomość musi być tekstem."}), 400

    pytanie = pytanie.strip()
    if not pytanie:
        return jsonify({"odpowiedz": "Napisz wiadomość."}), 400
    if len(pytanie) > MAX_MESSAGE_LENGTH:
        return jsonify({"odpowiedz": "Wiadomość jest za długa."}), 400

    wynik = odpowiedz(pytanie)
    return jsonify({"odpowiedz": wynik})


@app.route("/reset", methods=["POST"])
def reset():
    session.clear()
    return jsonify({"status": "ok", "odpowiedz": "Rozmowa została rozpoczęta od nowa."})


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "shop-chatbot"})


@app.errorhandler(413)
def za_duzy_plik(_blad):
    return jsonify({"odpowiedz": "Wysłane dane są za duże."}), 413


if __name__ == "__main__":
    app.run(debug=True)
