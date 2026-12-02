"""Test del magazzino: prelievo ("In magazzino" -> "Pronto per consegna"), consegna, rientro,
salvataggio dall'editor che non tocca consegne e scarichi, avviso di disponibilita'.
Gira su una cartella dati temporanea (APPDATA finto): non tocca i dati reali.
    python scripts/test_magazzino_prelievo.py
"""
import io
import os
import re
import sys
import tempfile
from html.parser import HTMLParser

TMP = tempfile.mkdtemp(prefix="gestionale_test_")
os.environ["APPDATA"] = TMP
os.environ["GESTIONALE_DB_PATH"] = os.path.join(TMP, "test.db")
sys.argv = ["gestionale.py"]
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from werkzeug.datastructures import MultiDict  # noqa: E402
import gestionale as g  # noqa: E402
from models import SessionLocal, Utente, ArticoloMagazzino, MovimentoMagazzino  # noqa: E402

app = g.app
app.config["TESTING"] = True
ERRORI = []


def verifica(cond, msg):
    print(("  OK  " if cond else "  NO  ") + msg)
    if not cond:
        ERRORI.append(msg)


db = SessionLocal()
db.add(Utente(username="vale", password_hash="x", full_name="Vale Prova", role="amministratore", sigla="VA"))
art = ArticoloMagazzino(codice="M1", descrizione="Collante", unita="PZ", giacenza=10.0, costo=5.0)
db.add(art)
db.commit()
AID = art.id
db.close()

c = app.test_client()
with c.session_transaction() as s:
    s["user_id"], s["user_name"], s["user_role"], s["user_sigla"] = "vale", "Vale Prova", "amministratore", "VA"


def stato():
    a = [x for x in g._articoli_magazzino_con_disponibilita() if x["id"] == AID][0]
    return a["giacenza"], a["prenotato"], a["disponibile"]


def movimenti(q):
    d = SessionLocal()
    try:
        return [(m.tipo, m.quantita) for m in d.query(MovimentoMagazzino).filter_by(preventivo_id=q).order_by(MovimentoMagazzino.id)]
    finally:
        d.close()


class Campi(HTMLParser):
    """Campi del form dell'editor come li invia il browser."""
    def __init__(self):
        super().__init__()
        self.campi, self.sel = [], None

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "input" and a.get("name") and a.get("type") not in ("checkbox", "submit", "button", "file"):
            self.campi.append((a["name"], a.get("value", "")))
        elif tag == "select" and a.get("name"):
            self.sel = [a["name"], None]
        elif tag == "option" and self.sel is not None and (self.sel[1] is None or "selected" in a):
            self.sel[1] = a.get("value", "")

    def handle_endtag(self, tag):
        if tag == "select" and self.sel:
            self.campi.append(tuple(self.sel))
            self.sel = None


def form_editor(q):
    html = c.get(f"/preventivo/edit/{q}").get_data(as_text=True)
    p = Campi()
    p.feed(re.search(r'<form[^>]*id="grid-form".*?</form>', html, re.S).group(0))
    return p.campi


def salva(q, campi, extra=()):
    return c.post(f"/salva-righe/{q}", data=MultiDict(list(campi) + list(extra) + [("is_ajax", "1")])).get_json()


def preleva(q, indici):
    return c.post(f"/consegna/{q}/marca-pronto", data={"selected_items[]": [str(i) for i in indici]}).get_json()


def bolla(q, indici, **qt):
    data = {"selected_items[]": [str(i) for i in indici], "ddt_causale": "Vendita"}
    if qt:
        data["parziale"] = "1"
        data.update({k: str(v) for k, v in qt.items()})
    return c.post(f"/consegna/{q}/crea-bolla", data=data).get_json()


def consegna(q, indici):
    return c.post(f"/consegna/{q}/marca-consegnato", content_type="multipart/form-data",
                  data={"selected_items[]": [str(i) for i in indici], "file": (io.BytesIO(b"%PDF"), "f.pdf")}).get_json()


def annulla(q, indici, target, keep="false"):
    return c.post(f"/consegna/{q}/annulla-stato", data={"target_status": target, "keep_bolla": keep,
                                                       "indices[]": [str(i) for i in indici]}).get_json()


def riga_mag(qt, **kw):
    return {"articolo": "Collante", "unt": "PZ", "qt": str(qt), "prezzo_catalogo": "5,00",
            "id_articolo_magazzino": str(AID), **kw}


def prev(q, righe, **kw):
    g.save_quote(q, {"numero": q, "id_cliente": "CL-1", "cliente": "Prova", "rag_sociale": "Prova Srl",
                     "indirizzo": "Via Roma 1", "cap": "04011", "comune": "Aprilia", "provincia": "LT",
                     "stato": "Confermato", "tipo_preventivo": "standard", "data": "2026-11-15",
                     "righe": righe, **kw})


print("1. Prelievo: 'In magazzino' -> 'Pronto per consegna' scala la giacenza, la consegna no")
prev("PREV-1", [riga_mag(4)])
verifica(stato() == (10, 4, 6), f"in magazzino: giacenza 10, prenotati 4, disponibili 6 {stato()}")
html = c.get("/consegna/PREV-1").get_data(as_text=True)
verifica("In magazzino" in html and 'data-magazzino="true"' in html, "pagina consegna: stato «In magazzino»")
verifica(preleva("PREV-1", [0])["success"], "prelievo registrato")
x = g.load_quote("PREV-1")["righe"][0]
verifica(x["stato_consegna"] == "Pronto per Consegna" and x["magazzino_scaricato"] == "4", "riga pronta e prelevata")
verifica(stato() == (6, 0, 6), f"dopo il prelievo: giacenza 6, prenotati 0 {stato()}")
verifica("fa-dolly\"></i>&nbsp;Prelevato<" in c.get("/consegna/PREV-1").get_data(as_text=True), "pagina consegna: «Prelevato»")
verifica(bolla("PREV-1", [0])["success"] and consegna("PREV-1", [0])["success"], "bolla e consegna")
verifica(stato() == (6, 0, 6), f"la consegna non scala di nuovo {stato()}")
verifica(movimenti("PREV-1") == [("scarico", -4.0)], f"un solo movimento di scarico {movimenti('PREV-1')}")

print("2. Annullo: riportata 'In magazzino' la merce rientra")
verifica(annulla("PREV-1", [0], "Da Consegnare")["success"], "consegna annullata fino a «In magazzino»")
verifica(stato() == (10, 4, 6), f"merce rientrata e di nuovo prenotata {stato()}")

print("3. Consegna parziale dopo il prelievo")
prev("PREV-2", [riga_mag(5)])
preleva("PREV-2", [0])
verifica(stato()[0] == 5, f"prelevati 5 (giacenza {stato()[0]})")
verifica(bolla("PREV-2", [0], qt_0=2)["success"] and consegna("PREV-2", [0])["success"], "consegnati 2 di 5")
x = g.load_quote("PREV-2")["righe"][0]
verifica(x["stato_consegna"] == "Pronto per Consegna" and stato()[0] == 5, f"rimanenza pronta, giacenza ferma a 5 ({stato()[0]})")
verifica(annulla("PREV-2", [0], "Da Consegnare")["success"], "rimanenza rimessa «In magazzino»")
x = g.load_quote("PREV-2")["righe"][0]
verifica(x["magazzino_scaricato"] == "2" and stato()[0] == 8, f"rientrano i 3 non consegnati (giacenza {stato()[0]})")
verifica(abs(stato()[1] - 3 - 4) < 1e-9, f"prenotati: 3 di PREV-2 e 4 di PREV-1 ({stato()[1]})")

print("4. Editor aperto prima della consegna e salvato dopo: consegne e scarichi non cambiano")
prev("PREV-3", [riga_mag(3, stato_consegna="Pronto per Consegna"), {"articolo": "Gres", "unt": "MQ", "qt": "20"}])
vecchio = form_editor("PREV-3")
verifica(any(k == "r[0][rid]" for k, _ in vecchio) and not any(k.endswith("[magazzino_scaricato]") for k, _ in vecchio),
         "l'editor manda il codice della riga, non i dati di consegna")
g0 = stato()[0]
bolla("PREV-3", [0])
consegna("PREV-3", [0])
dopo_consegna = stato()
r = salva("PREV-3", vecchio)
x = g.load_quote("PREV-3")["righe"][0]
verifica(r["success"] and x["stato_consegna"] == "Consegnato" and x["magazzino_scaricato"] == "3", "riga ancora consegnata e scaricata")
verifica(stato() == dopo_consegna and dopo_consegna[0] == g0 - 3, f"nessuna prenotazione fantasma {stato()}")

print("5. Righe spostate: ognuna tiene i suoi dati e ordini/bolle le seguono")
prev("PREV-4", [{"articolo": "Gres", "unt": "MQ", "qt": "20", "stato_consegna": "Consegnato", "qt_consegnata": "20"},
                {"articolo": "Battiscopa", "unt": "PZ", "qt": "10"}],
     ordini_fornitore=[{"ordine_id": "O4", "numero_conferma": "C4", "azienda": "F", "indici_righe": [0]}])
f = form_editor("PREV-4")
f = [(k.replace("r[0]", "r[X]").replace("r[1]", "r[0]").replace("r[X]", "r[1]"), v) for k, v in f]   # trascinamento
salva("PREV-4", f)
p = g.load_quote("PREV-4")
verifica([r["articolo"] for r in p["righe"]] == ["Battiscopa", "Gres"], "ordine nuovo delle righe salvato")
verifica(p["righe"][1].get("stato_consegna") == "Consegnato" and not p["righe"][0].get("stato_consegna"),
         "lo stato di consegna segue la sua riga")
verifica(p["ordini_fornitore"][0]["indici_righe"] == [1], "l'ordine fornitore segue la sua riga")

print("6. Pagina aperta prima dell'aggiornamento (form senza codici): abbinamento per posizione, niente doppioni")
f = [(k, v) for k, v in form_editor("PREV-4") if not k.endswith("[rid]")]
salva("PREV-4", f)
verifica(len(g.load_quote("PREV-4")["righe"]) == 2, "sempre 2 righe")

print("7. Riga gia' prelevata: non si elimina e la quantita' non scende sotto il prelevato")
prev("PREV-5", [riga_mag(2, stato_consegna="Pronto per Consegna")])
preleva("PREV-5", [0])
c.post("/salva-righe/PREV-5?delete_row=0", data=MultiDict(form_editor("PREV-5")))
verifica(len(g.load_quote("PREV-5")["righe"]) == 1, "riga prelevata non eliminata")
f = [(k, "1" if k == "r[0][qt]" else v) for k, v in form_editor("PREV-5")]
r = salva("PREV-5", f)
verifica(g.load_quote("PREV-5")["righe"][0]["qt"] == "2" and r["avvisi"], "quantità riportata a 2 con avviso")

print("8. Avvisi quando si prenota oltre la giacenza (entro e oltre la tolleranza del 15%)")
d = SessionLocal(); d.get(ArticoloMagazzino, AID).giacenza = 100.0; d.commit(); d.close()   # rettifica di prova
prev("PREV-6", [], stato="Bozza")
giac, pren, disp = stato()
nuova = lambda q: [("r[0][articolo]", "Collante"), ("r[0][unt]", "PZ"), ("r[0][qt]", str(q)),
                   ("r[0][prezzo_catalogo]", "5,00"), ("r[0][id_articolo_magazzino]", str(AID))]
r = salva("PREV-6", form_editor("PREV-6"), nuova(int(disp) + 10))
verifica(r["success"] and any("entro la tolleranza" in a for a in r["avvisi"]), f"oltre la giacenza, entro il 15% ({r['avvisi']})")
x = g.load_quote("PREV-6")["righe"][0]
verifica(x.get("prenotato_il") == g.datetime.date.today().isoformat(), "riga nuova con la data di prenotazione")
r = salva("PREV-6", form_editor("PREV-6"))
verifica(not r["avvisi"], "nessun nuovo avviso se la quantità non aumenta")
f = [(k, str(int(disp) + 30) if k == "r[0][qt]" else v) for k, v in form_editor("PREV-6")]
r = salva("PREV-6", f)
verifica(any("oltre la tolleranza" in a for a in r["avvisi"]), f"oltre il 115%: avviso più forte ({r['avvisi']})")
a = [x for x in g._articoli_magazzino_con_disponibilita() if x["id"] == AID][0]
verifica(a["sovraprenotato"] and abs(a["prenotabile"] - (a["giacenza"] * 1.15 - a["prenotato"])) < 1e-6, "articolo segnato e prenotabile calcolato")
html = c.get("/magazzino").get_data(as_text=True)
verifica('row-oltre' in html and 'icona-oltre' in html and 'verifica i preventivi vecchi' in html, "pagina Magazzino: riga rossa con triangolo e avviso")
verifica('data-pane="prenotazioni"' in html and "PREV-6" in html, "scheda Prenotazioni con i preventivi")
verifica("Oltre giacenza" in c.get("/preventivo/edit/PREV-6").get_data(as_text=True), "editor: badge «Oltre giacenza»")

print("8b. Da quanto tempo: le prenotazioni vecchie in cima")
prev("PREV-VECCHIO", [riga_mag(1)], stato="Inviato", data="2026-09-01")
pr = g.calcola_prenotazioni_magazzino()[AID]["preventivi"]
verifica(pr[0]["numero"] == "PREV-VECCHIO" and pr[0]["dal"] == "2026-09-01" and pr[0]["giorni"] > 60,
         f"la più vecchia è in cima con la data del preventivo ({pr[0]['numero']}, {pr[0]['giorni']} gg)")

print("8c. Preventivo annullato e poi riaperto: il materiale torna prenotato")
p = g.load_quote("PREV-VECCHIO"); p["stato"] = "Annullato"; g.save_quote("PREV-VECCHIO", p)
verifica(not any(x["numero"] == "PREV-VECCHIO" for x in g.calcola_prenotazioni_magazzino()[AID]["preventivi"]), "annullato: prenotazione libera")
from werkzeug.security import generate_password_hash  # noqa: E402
d = SessionLocal(); d.query(Utente).filter_by(username="vale").first().password_hash = generate_password_hash("pw"); d.commit(); d.close()
r = c.post("/preventivo/PREV-VECCHIO/sblocca", json={"password": "pw"}).get_json()
verifica(r["success"] and g.load_quote("PREV-VECCHIO")["righe"][0].get("id_articolo_magazzino") == str(AID), "riaperto in Bozza, riga ancora legata al magazzino")
verifica(any(x["numero"] == "PREV-VECCHIO" for x in g.calcola_prenotazioni_magazzino()[AID]["preventivi"]), "di nuovo prenotato")
r = c.get("/preventivo/PREV-6/clona").get_json()
nuovo = g.load_quote(r["nuovo_id"])["righe"][0]
verifica(nuovo.get("prenotato_il") == g.datetime.date.today().isoformat() and not nuovo.get("rid"), "preventivo clonato: prenotazione con la data di oggi")

print("9. Riga alterata (scaricato perso dopo la consegna): niente doppio scarico")
prev("PREV-7", [riga_mag(2, stato_consegna="Pronto per Consegna")])
bolla("PREV-7", [0])
consegna("PREV-7", [0])
g0 = stato()[0]
p = g.load_quote("PREV-7")
p["righe"][0].pop("magazzino_scaricato")       # come faceva il vecchio bug dell'editor
p["righe"][0]["stato_consegna"] = "In Bolla"
g.save_quote("PREV-7", p)
consegna("PREV-7", [0])
verifica(stato()[0] == g0, f"giacenza invariata ({stato()[0]} = {g0})")
verifica(g.load_quote("PREV-7")["righe"][0].get("magazzino_scaricato") == "2", "campo scaricato ricostruito")

print("10. Tolleranza modificabile da CEO e amministratori")
verifica(g.tolleranza_pct() == 15, "predefinita 15%")
html = c.get("/magazzino").get_data(as_text=True)
verifica('id="tollFab"' in html and "15%" in html, "tasto tolleranza visibile all'amministratore")
r = c.post("/magazzino/tolleranza", json={"tolleranza_pct": "120"})
verifica(r.status_code == 400 and g.tolleranza_pct() == 15, "valore fuori intervallo rifiutato")
r = c.post("/magazzino/tolleranza", json={"tolleranza_pct": "30"}).get_json()
verifica(r["success"] and g.tolleranza_pct() == 30, "salvata al 30%")
a = [x for x in g._articoli_magazzino_con_disponibilita() if x["id"] == AID][0]
verifica(abs(a["prenotabile"] - (max(a["giacenza"], 0) * 1.3 - a["prenotato"])) < 1e-6, "prenotabili ricalcolati col 30%")
verifica("fino al 30% oltre" in c.get("/magazzino").get_data(as_text=True), "legenda aggiornata")
with c.session_transaction() as s:
    s["user_role"] = "venditore"
verifica('id="tollFab"' not in c.get("/magazzino").get_data(as_text=True), "il venditore non vede il tasto")
r = c.post("/magazzino/tolleranza", json={"tolleranza_pct": "50"})
verifica(r.status_code == 403 and g.tolleranza_pct() == 30, "il venditore non può cambiarla")
with c.session_transaction() as s:
    s["user_role"] = "ceo"
verifica(c.post("/magazzino/tolleranza", json={"tolleranza_pct": 0}).get_json()["success"] and g.tolleranza_pct() == 0, "il CEO la porta a 0%")

print()
print("Tutti i controlli superati." if not ERRORI else f"{len(ERRORI)} controlli NON superati.")
sys.exit(1 if ERRORI else 0)
