"""Estrattore TikTok Research API -> CSV per abm.py e statistiche.py.

Fasi (ognuna riprende da dove si era fermata; la quota giornaliera si azzera
a mezzanotte UTC, quindi basta rilanciare lo stesso comando il giorno dopo):

  video        video con almeno un hashtag della query, per finestre di date
  rete         following e followers degli autori (+ eventuale espansione)
  interazioni  video piaciuti e ripostati da ogni utente della rete
  csv          costruisce i CSV nel formato degli script della tesi
  tutto        le quattro fasi in ordine
  stato        avanzamento e quota usata oggi

Uso:  python estrai_tiktok.py tutto --config config_estrazione.json
Credenziali: TIKTOK_CLIENT_KEY e TIKTOK_CLIENT_SECRET nel file .env accanto
alla configurazione. Unica dipendenza esterna: requests.

Un video entra nei dati SOLO perché ha almeno un hashtag di `hashtag_query`.
Gli altri hashtag del video (anche #fyp, #perte, ...) restano in video.csv e
video_hashtag.csv come semplice informazione, ma non decidono nulla.

LIMITI DELL'API DA TENERE PRESENTI (vedi la guida):
  - l'API non restituisce l'ORA di like e repost: in like.csv e repost.csv si
    usa l'ora di pubblicazione del video (colonna orario_approssimato = 1);
  - gli utenti sono identificati dallo username (l'API non dà un id numerico);
  - liste di follow e like private o nascoste risultano "non_disponibile".
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE = "https://open.tiktokapis.com/v2"
TOKEN_URL = BASE + "/oauth/token/"
# nome -> (percorso, tipo di quota, campi richiesti, chiavi possibili della lista)
ENDPOINT = {
    "video":     ("/research/video/query/", "generale",
                  "id,create_time,username,hashtag_names,region_code,video_description,"
                  "like_count,comment_count,share_count,view_count", ["videos"]),
    "following": ("/research/user/following/", "follow", None, ["user_following"]),
    "followers": ("/research/user/followers/", "follow", None, ["user_followers"]),
    "liked":     ("/research/user/liked_videos/", "generale", "id,create_time,username,hashtag_names",
                  ["user_liked_videos", "liked_videos"]),
    "reposted":  ("/research/user/reposted_videos/", "generale", "id,create_time,username,hashtag_names",
                  ["user_reposted_videos", "reposted_videos"]),
}

DEFAULT = {
    "cartella_lavoro": "raccolta",          # risposte grezze, ripresa, quota
    "cartella_csv": "dati_reali",           # CSV finali, da passare a carica_rete / da_csv
    "file_quota": None,                     # es. "quota_condivisa.json" per più raccolte con le stesse chiavi
    "region_code": [],                      # es. ["IT"]; vuoto = tutte le regioni
    "giorni_per_finestra": 7,               # 1..30; più piccolo = meno lavoro perso se la quota finisce
    # direzione: "followers" = chi segue almeno un autore (può vedere i suoi video);
    #            "entrambe" = anche chi è seguito da un autore (comportamento delle versioni precedenti)
    # criterio:  "casuale" = campione casuale riproducibile (seme) tra i candidati;
    #            "piu_collegati" = i candidati collegati a più autori
    "espansione": {"attiva": True, "direzione": "entrambe", "min_autori_collegati": 2,
                   "criterio": "piu_collegati", "max_utenti": 2000, "seme": 0},
    "interazioni_anche_espansione": True,
    "max_utenti_interazioni": None,         # es. 2000: like/repost solo per un campione casuale; None = tutti
    "seme_interazioni": 0,
    "max_pagine_follow": 50,                # x100 account per utente e per direzione
    "max_pagine_interazioni": 10,           # x100 video per utente e per endpoint
    "limite_generale_giornaliero": 1000,    # video, like, repost
    "limite_follow_giornaliero": 20000,     # following, followers
    "riserva_quota": 20,                    # richieste lasciate libere ogni giorno
    "pausa_secondi": 1.0,
    "max_errori_consecutivi": 25,
    "max_hashtag_altro": 50,                # hashtag non della query elencati in hashtag.csv
}

# voci di configurazioni vecchie, accettate ma ignorate
VOCI_DISMESSE = {"hashtag_generici"}


class QuotaEsaurita(Exception):
    pass


class ErroreAPI(Exception):
    def __init__(self, http, codice, messaggio, log_id):
        super().__init__(f"HTTP {http}, codice {codice}: {messaggio} (log_id={log_id})")
        self.http, self.codice = http, codice


# --- utilità -------------------------------------------------------------------
def ora_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def scrivi_atomico(percorso: Path, testo: str) -> None:
    tmp = percorso.with_name(percorso.name + ".tmp")
    tmp.write_text(testo, encoding="utf-8")
    os.replace(tmp, percorso)


def leggi_json(percorso: Path, default=None):
    return json.loads(percorso.read_text(encoding="utf-8")) if percorso.exists() else default


def carica_env(percorso: Path) -> None:
    if not percorso.exists():
        return
    for riga in percorso.read_text(encoding="utf-8-sig").splitlines():
        riga = riga.strip()
        if riga and not riga.startswith("#") and "=" in riga:
            k, v = riga.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def norm_tag(h: str) -> str:
    return h.strip().lstrip("#").lower()


def norm_user(u) -> str:
    return str(u or "").strip().lstrip("@").lower()


# --- configurazione --------------------------------------------------------------
def carica_config(percorso: Path, override: dict) -> dict:
    grezza = json.loads(percorso.read_text(encoding="utf-8-sig"))
    dismesse = sorted(VOCI_DISMESSE & set(grezza))
    if dismesse:
        print(f"Nota: {', '.join(dismesse)} non è più usato e viene ignorato; "
              "si può togliere dalla configurazione.", file=sys.stderr)
    grezza = {k: v for k, v in grezza.items() if k not in VOCI_DISMESSE}
    cfg = {**DEFAULT, **grezza}
    cfg["espansione"] = {**DEFAULT["espansione"], **grezza.get("espansione", {})}
    cfg.update({k: v for k, v in override.items() if v is not None})
    cfg["hashtag_query"] = [norm_tag(h) for h in cfg.get("hashtag_query", []) if norm_tag(h)]
    if not cfg["hashtag_query"]:
        raise ValueError("hashtag_query deve contenere almeno un hashtag")
    inizio, fine = date.fromisoformat(cfg["start_date"]), date.fromisoformat(cfg["end_date"])
    oggi = datetime.now(timezone.utc).date()
    if inizio > fine:
        raise ValueError("start_date deve precedere o coincidere con end_date")
    if fine >= oggi:
        raise ValueError("end_date deve essere nel passato (l'API indicizza i video con ritardo)")
    if fine > oggi - timedelta(days=2):
        print("Attenzione: i video possono comparire nell'API fino a 48 ore dopo la pubblicazione; "
              "conviene end_date di almeno 2-3 giorni fa.", file=sys.stderr)
    if not 1 <= int(cfg["giorni_per_finestra"]) <= 30:
        raise ValueError("giorni_per_finestra deve essere tra 1 e 30")
    esp = cfg["espansione"]
    if esp["direzione"] not in ("followers", "entrambe"):
        raise ValueError("espansione.direzione deve essere \"followers\" o \"entrambe\"")
    if esp["criterio"] not in ("casuale", "piu_collegati"):
        raise ValueError("espansione.criterio deve essere \"casuale\" o \"piu_collegati\"")
    if int(esp["min_autori_collegati"]) < 1 or int(esp["max_utenti"]) < 0:
        raise ValueError("espansione: min_autori_collegati >= 1 e max_utenti >= 0")
    m = cfg.get("max_utenti_interazioni")
    if m is not None and int(m) < 1:
        raise ValueError("max_utenti_interazioni deve essere un intero positivo oppure null")
    cfg["_inizio"], cfg["_fine"] = inizio, fine
    base = percorso.resolve().parent
    cfg["_lavoro"] = base / cfg["cartella_lavoro"]
    cfg["_csv"] = base / cfg["cartella_csv"]
    cfg["_base"] = base
    cfg["_quota"] = base / cfg["file_quota"] if cfg.get("file_quota") else cfg["_lavoro"] / "quota.json"
    return cfg


def finestre(inizio: date, fine: date, giorni: int):
    while inizio <= fine:
        stop = min(inizio + timedelta(days=giorni - 1), fine)
        yield inizio.strftime("%Y%m%d"), stop.strftime("%Y%m%d")
        inizio = stop + timedelta(days=1)


def query_video(cfg) -> dict:
    cond = [{"operation": "IN", "field_name": "hashtag_name", "field_values": cfg["hashtag_query"]}]
    if cfg["region_code"]:
        cond.append({"operation": "IN", "field_name": "region_code",
                     "field_values": [r.upper() for r in cfg["region_code"]]})
    return {"and": cond}


# --- quota e client ----------------------------------------------------------------
class Quota:
    """Conta le richieste per giorno UTC e si ferma prima del limite. Non vede le
    richieste fatte oggi da altri programmi con le stesse credenziali."""

    def __init__(self, percorso: Path, cfg: dict):
        self.percorso = percorso
        r = cfg["riserva_quota"]
        self.limiti = {"generale": cfg["limite_generale_giornaliero"] - r,
                       "follow": cfg["limite_follow_giornaliero"] - r}
        self.dati = leggi_json(percorso, {})

    @staticmethod
    def oggi() -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def usate(self, tipo: str) -> int:
        return self.dati.get(self.oggi(), {}).get(tipo, 0)

    def consuma(self, tipo: str) -> None:
        if self.usate(tipo) >= self.limiti[tipo]:
            raise QuotaEsaurita(f"quota giornaliera '{tipo}' raggiunta ({self.usate(tipo)} richieste oggi)")
        giorno = self.dati.setdefault(self.oggi(), {})
        giorno[tipo] = giorno.get(tipo, 0) + 1
        scrivi_atomico(self.percorso, json.dumps(self.dati, indent=1))


class Client:
    def __init__(self, key: str, secret: str, quota: Quota, pausa: float, session=None):
        import requests
        self.req = requests
        self.s = session or requests.Session()
        self.key, self.secret, self.quota, self.pausa = key, secret, quota, pausa
        self.token, self.scadenza = None, 0.0

    def _autentica(self) -> None:
        for tentativo in range(5):
            try:
                r = self.s.post(TOKEN_URL, data={"client_key": self.key, "client_secret": self.secret,
                                                 "grant_type": "client_credentials"},
                                headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=60)
            except (self.req.Timeout, self.req.ConnectionError):
                r = None
            if r is not None and r.status_code < 500:
                break
            attesa = 2 ** tentativo * 5
            stato = f"HTTP {r.status_code}" if r is not None else "nessuna risposta"
            print(f"[token] server TikTok non disponibile ({stato}), nuovo tentativo tra {attesa} s",
                  file=sys.stderr)
            time.sleep(attesa)
        else:
            raise RuntimeError("Il server di autenticazione di TikTok non risponde (errori 5xx o di rete "
                               "ripetuti). Non è un problema di credenziali: riprovare più tardi o da "
                               "un'altra rete.")
        try:
            p = r.json()
        except ValueError:
            p = {}
        if not r.ok or not p.get("access_token"):
            dettaglio = p.get("error_description") or p.get("error") or r.text[:200]
            raise RuntimeError(f"Autenticazione fallita (HTTP {r.status_code}: {dettaglio}). "
                               "Controllare client key/secret e l'approvazione Research API")
        self.token = p["access_token"]
        self.scadenza = time.monotonic() + max(60, int(p.get("expires_in", 7200)) - 120)

    def chiama(self, nome: str, body: dict) -> dict:
        percorso, tipo, campi, _ = ENDPOINT[nome]
        params = {"fields": campi} if campi else None
        rinnovato = False
        for tentativo in range(5):
            if not self.token or time.monotonic() >= self.scadenza:
                self._autentica()
            self.quota.consuma(tipo)
            time.sleep(self.pausa)
            try:
                r = self.s.post(BASE + percorso, params=params, json=body, timeout=90,
                                headers={"Authorization": f"Bearer {self.token}"})
            except (self.req.Timeout, self.req.ConnectionError):
                time.sleep(2 ** tentativo * 3)
                continue
            if r.status_code == 401 and not rinnovato:
                self.token, rinnovato = None, True
                continue
            if r.status_code == 429:
                raise QuotaEsaurita("HTTP 429 dall'API (limite raggiunto)")
            if r.status_code >= 500:
                time.sleep(2 ** tentativo * 3)
                continue
            try:
                p = r.json()
            except ValueError:
                p = {}
            err = p.get("error") or {}
            if r.ok and err.get("code") == "ok" and isinstance(p.get("data"), dict):
                return p["data"]
            raise ErroreAPI(r.status_code, err.get("code"), err.get("message"), err.get("log_id"))
        raise RuntimeError(f"{nome}: errori di rete/server ripetuti; riprovare più tardi")


def lista(data: dict, nome: str) -> list:
    for chiave in ENDPOINT[nome][3]:
        if isinstance(data.get(chiave), list):
            return data[chiave]
    return []


# --- fase 1: video -------------------------------------------------------------------
def cartella_video(cfg) -> Path:
    return cfg["_lavoro"] / "grezzi" / "video"


def fase_video(cfg, client) -> None:
    cart = cartella_video(cfg)
    cart.mkdir(parents=True, exist_ok=True)
    tutte = list(finestre(cfg["_inizio"], cfg["_fine"], int(cfg["giorni_per_finestra"])))
    for n, (a, b) in enumerate(tutte, 1):
        file = cart / f"{a}_{b}.jsonl"
        if file.exists():
            continue
        body = {"query": query_video(cfg), "start_date": a, "end_date": b,
                "max_count": 100, "is_random": False}
        visti, righe, pagine = set(), [], 0
        while True:
            data = client.chiama("video", body)
            pagine += 1
            for v in lista(data, "video"):
                if isinstance(v, dict) and "id" in v and str(v["id"]) not in visti:
                    visti.add(str(v["id"]))
                    righe.append(json.dumps(v, ensure_ascii=False))
            if not data.get("has_more"):
                break
            cur, sid = data.get("cursor"), data.get("search_id")
            if cur is None or not sid or cur == body.get("cursor"):
                raise RuntimeError(f"Finestra {a}-{b}: paginazione bloccata (cursor/search_id non validi)")
            body = {**body, "cursor": cur, "search_id": sid}
        scrivi_atomico(file, "\n".join(righe) + ("\n" if righe else ""))
        print(f"[video] finestra {n}/{len(tutte)} {a}-{b}: {len(righe)} video, {pagine} richieste")


def leggi_video(cfg) -> dict:
    """id -> video, solo video con almeno un hashtag della query e nel periodo."""
    query = set(cfg["hashtag_query"])
    t0 = datetime.combine(cfg["_inizio"], datetime.min.time(), timezone.utc).timestamp()
    t1 = datetime.combine(cfg["_fine"] + timedelta(days=1), datetime.min.time(), timezone.utc).timestamp()
    video = {}
    for file in sorted(cartella_video(cfg).glob("*.jsonl")):
        # split("\n") e non splitlines(): le descrizioni possono contenere caratteri
        # come U+2028 che splitlines() tratta come "a capo", spezzando il JSON.
        for n, riga in enumerate(file.read_text(encoding="utf-8").split("\n"), 1):
            if not riga.strip():
                continue
            try:
                v = json.loads(riga)
            except json.JSONDecodeError as e:
                raise RuntimeError(f"{file.name}, riga {n}: JSON non valido ({e})") from None
            tags = [norm_tag(h) for h in (v.get("hashtag_names") or [])]
            autore = norm_user(v.get("username"))
            ct = v.get("create_time")
            if autore and isinstance(ct, (int, float)) and t0 <= ct < t1 and query & set(tags):
                video[str(v["id"])] = {**v, "username": autore, "hashtag_names": tags}
    return video


def autori(cfg) -> list:
    conta = Counter(v["username"] for v in leggi_video(cfg).values())
    lista_autori = sorted(conta, key=lambda u: (-conta[u], u))
    lim = cfg.get("max_utenti_prova")
    return lista_autori[:lim] if lim else lista_autori


def finestre_completate(cfg) -> tuple[int, int]:
    tutte = list(finestre(cfg["_inizio"], cfg["_fine"], int(cfg["giorni_per_finestra"])))
    fatte = sum((cartella_video(cfg) / f"{a}_{b}.jsonl").exists() for a, b in tutte)
    return fatte, len(tutte)


# --- download per utente (rete e interazioni) ----------------------------------------
def file_utente(cfg, nome: str, utente: str) -> Path:
    return cfg["_lavoro"] / "grezzi" / nome / f"{utente}.json"


def scarica_utente(client, nome: str, utente: str, max_pagine: int, ferma=None) -> dict:
    elementi, body = [], {"username": utente, "max_count": 100}
    for _ in range(max_pagine):
        data = client.chiama(nome, body)
        pagina = lista(data, nome)
        elementi.extend(pagina)
        cur = data.get("cursor")
        if not data.get("has_more") or cur is None or cur == body.get("cursor"):
            return {"elementi": elementi, "completo": True}
        if ferma and pagina and ferma(pagina):
            return {"elementi": elementi, "completo": True}
        body = {**body, "cursor": cur}
    return {"elementi": elementi, "completo": False}


def compatta(nome: str, el: dict):
    if nome in ("following", "followers"):
        return norm_user(el.get("username"))
    return {"id": str(el.get("id")), "create_time": el.get("create_time"),
            "username": norm_user(el.get("username")),
            "hashtag_names": [norm_tag(h) for h in (el.get("hashtag_names") or [])]}


def scarica_per_utenti(cfg, client, nome: str, utenti: list, max_pagine: int, riprova: bool, ferma=None,
                       da_rifare=None, extra=None):
    cart = cfg["_lavoro"] / "grezzi" / nome
    cart.mkdir(parents=True, exist_ok=True)
    da_fare = []
    for u in utenti:
        f = file_utente(cfg, nome, u)
        rec = leggi_json(f) if f.exists() else None
        if (rec is None or (riprova and rec.get("stato") != "ok")
                or (da_rifare and rec.get("stato") == "ok" and da_rifare(rec))):
            da_fare.append(u)
    if not da_fare:
        return
    print(f"[{nome}] {len(utenti) - len(da_fare)}/{len(utenti)} utenti già scaricati, ne restano {len(da_fare)}")
    errori_di_fila, ultimo_codice = 0, None
    for i, u in enumerate(da_fare, 1):
        try:
            r = scarica_utente(client, nome, u, max_pagine, ferma)
            rec = {"utente": u, "stato": "ok", "completo": r["completo"], **(extra or {}),
                   "elementi": [compatta(nome, e) for e in r["elementi"] if isinstance(e, dict)]}
            errori_di_fila = 0
        except ErroreAPI as e:
            rec = {"utente": u, "stato": "non_disponibile", "http": e.http, "codice": e.codice,
                   "messaggio": str(e)}
            errori_di_fila = errori_di_fila + 1 if e.codice == ultimo_codice else 1
            ultimo_codice = e.codice
        rec["scaricato_utc"] = ora_utc()
        scrivi_atomico(file_utente(cfg, nome, u), json.dumps(rec, ensure_ascii=False))
        if errori_di_fila >= cfg["max_errori_consecutivi"]:
            raise RuntimeError(f"[{nome}] {errori_di_fila} errori di fila con codice '{ultimo_codice}': "
                               "probabile problema generale (permessi, parametri). Controllare e rilanciare "
                               "con --riprova-errori.")
        if i % 25 == 0 or i == len(da_fare):
            print(f"[{nome}] {i}/{len(da_fare)}")


def leggi_utente(cfg, nome: str, utente: str) -> dict | None:
    return leggi_json(file_utente(cfg, nome, utente))


# --- fase 2: rete ----------------------------------------------------------------------
def file_espansione(cfg) -> Path:
    return cfg["_lavoro"] / "espansione.json"


def chiave_casuale(seme, utente: str) -> float:
    """Numero pseudo-casuale in [0, 1) fisso per (seme, utente): ordinare per questa chiave
    e prendere i primi N equivale a un campione casuale semplice, riproducibile e
    STABILE (se la popolazione cambia un po', il campione cambia solo un po')."""
    return int(hashlib.sha1(f"{seme}:{utente}".encode()).hexdigest()[:15], 16) / 16 ** 15


def campione(popolazione, n, seme) -> list:
    if n is None or len(popolazione) <= n:
        return list(popolazione)
    return sorted(popolazione, key=lambda u: chiave_casuale(seme, u))[:int(n)]


def parametri_espansione(cfg) -> dict:
    e = cfg["espansione"]
    return {k: e[k] for k in ("direzione", "min_autori_collegati", "criterio", "max_utenti", "seme")}


def calcola_espansione(cfg, A: list) -> tuple[list, dict]:
    """Non-autori collegati ad almeno k autori distinti: i potenziali 'suscettibili'.

    direzione "followers": collegato = segue l'autore (compare tra i suoi followers),
        quindi può vedere i suoi video, come nell'ABM;
    direzione "entrambe":  anche chi è seguito dall'autore (versioni precedenti).
    criterio "piu_collegati": i candidati con più autori collegati;
    criterio "casuale": campione casuale semplice tra i candidati (chiave_casuale).

    Con "casuale" non si tengono in memoria tutti i candidati (con migliaia di autori
    possono essere milioni): si conservano solo quelli con chiave sotto una soglia che
    si abbassa quando sono troppi. Poiché la chiave di un utente non cambia, i conteggi
    dei candidati rimasti sono esatti e il risultato coincide con il campione casuale."""
    e = cfg["espansione"]
    k, cap, seme = int(e["min_autori_collegati"]), int(e["max_utenti"]), e["seme"]
    liste = ("followers",) if e["direzione"] == "followers" else ("following", "followers")
    autori_set = set(A)
    casuale = e["criterio"] == "casuale"
    limite_memoria = max(200_000, 50 * cap)
    soglia, conta = 1.0, Counter()
    for nome in liste:
        for a in A:
            rec = leggi_utente(cfg, nome, a)
            if not rec or rec["stato"] != "ok":
                continue
            for x in set(rec["elementi"]):
                if not x or x in autori_set:
                    continue
                if casuale and chiave_casuale(seme, x) >= soglia:
                    continue
                conta[x] += 1
            if casuale and len(conta) > limite_memoria:
                chiavi = sorted(chiave_casuale(seme, u) for u in conta)
                soglia = chiavi[len(chiavi) // 2]
                conta = Counter({u: c for u, c in conta.items() if chiave_casuale(seme, u) < soglia})
    candidati = [u for u, c in conta.items() if c >= k]
    if casuale:
        scelti = sorted(candidati, key=lambda u: chiave_casuale(seme, u))[:cap]
        if soglia < 1.0 and len(scelti) < cap:
            print("[rete] attenzione: candidati insufficienti dopo il filtro di memoria; "
                  "abbassare min_autori_collegati o max_utenti", file=sys.stderr)
    else:
        scelti = sorted(candidati, key=lambda u: (-conta[u], u))[:cap]
    distribuzione = Counter(min(conta[u], 5) for u in scelti)
    info = {"candidati_visti": len(candidati) if soglia == 1.0 else None,
            "autori_collegati_tra_gli_scelti": {("5+" if c == 5 else str(c)): n
                                                for c, n in sorted(distribuzione.items())}}
    return scelti, info


def utenti_rete(cfg) -> tuple[list, list]:
    A = autori(cfg)
    esp = leggi_json(file_espansione(cfg))
    return A, (esp["utenti"] if esp else [])


def utenti_interazioni(cfg) -> list:
    """Utenti di cui scaricare like e repost: tutti, oppure un campione casuale
    riproducibile di max_utenti_interazioni tra autori (+ espansione)."""
    A, E = utenti_rete(cfg)
    popolazione = A + ([u for u in E if u not in set(A)] if cfg["interazioni_anche_espansione"] else [])
    return campione(popolazione, cfg.get("max_utenti_interazioni"), f"interazioni-{cfg['seme_interazioni']}")


def fase_rete(cfg, client, riprova: bool) -> None:
    A = autori(cfg)
    if not A:
        raise RuntimeError("Nessun autore: eseguire prima la fase video (o nessun video trovato)")
    for nome in ("following", "followers"):
        scarica_per_utenti(cfg, client, nome, A, cfg["max_pagine_follow"], riprova)
    if not cfg["espansione"]["attiva"]:
        return
    esp = leggi_json(file_espansione(cfg))
    par = parametri_espansione(cfg)
    # si ricalcola se cambiano gli autori O i parametri dell'espansione
    if esp is None or esp.get("lista_autori") != A or esp.get("parametri") != par:
        E, info = calcola_espansione(cfg, A)
        scrivi_atomico(file_espansione(cfg), json.dumps({"autori": len(A), "lista_autori": A, "parametri": par,
                                                          "utenti": E, **info, "calcolato_utc": ora_utc()},
                                                         indent=1))
        verbo = "segue" if par["direzione"] == "followers" else "è collegato a"
        print(f"[rete] espansione ({par['criterio']}): {len(E)} non-autori; ognuno {verbo} almeno "
              f"{par['min_autori_collegati']} autori. Autori collegati: {info['autori_collegati_tra_gli_scelti']}")
    else:
        E = esp["utenti"]
    scarica_per_utenti(cfg, client, "following", E, cfg["max_pagine_follow"], riprova)


# --- fase 3: interazioni -----------------------------------------------------------------
def fase_interazioni(cfg, client, riprova: bool) -> None:
    A, E = utenti_rete(cfg)
    if not A:
        raise RuntimeError("Nessun autore: eseguire prima le fasi video e rete")
    utenti = utenti_interazioni(cfg)
    if cfg.get("max_utenti_interazioni"):
        print(f"[interazioni] campione casuale di {len(utenti)} utenti "
              f"(su {len(A) + (len(E) if cfg['interazioni_anche_espansione'] else 0)})")
    t0 =datetime.combine(cfg["_inizio"], datetime.min.time(), timezone.utc).timestamp()
    # liked: il cursor dell'API segue la data di creazione dei video, quindi ci si può
    # fermare quando un'intera pagina è precedente al periodo studiato.
    vecchia = lambda pagina: all((v.get("create_time") or 0) < t0 for v in pagina if isinstance(v, dict))
    # una lista di like scaricata con uno start_date più tardo si è fermata troppo presto:
    # se il periodo ora comincia prima, va riscaricata
    troncata = lambda rec: rec.get("completo") and rec.get("dal", "0000-00-00") > cfg["start_date"]
    scarica_per_utenti(cfg, client, "liked", utenti, cfg["max_pagine_interazioni"], riprova, ferma=vecchia,
                       da_rifare=troncata, extra={"dal": cfg["start_date"]})
    scarica_per_utenti(cfg, client, "reposted", utenti, cfg["max_pagine_interazioni"], riprova)


# --- fase 4: CSV ---------------------------------------------------------------------------
def iso(ts) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).isoformat()


def scrivi_csv(percorso: Path, intestazione: list, righe) -> int:
    n = 0
    with percorso.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(intestazione)
        for r in righe:
            w.writerow(r)
            n += 1
    return n


def fase_csv(cfg) -> dict:
    video = leggi_video(cfg)
    A, E = utenti_rete(cfg)
    utenti = A + [u for u in E if u not in set(A)]
    U = set(utenti)
    video = {k: v for k, v in video.items() if v["username"] in U}
    out = cfg["_csv"]
    out.mkdir(parents=True, exist_ok=True)

    archi = set()
    for u in utenti:
        rec = leggi_utente(cfg, "following", u)
        if rec and rec["stato"] == "ok":
            archi.update((u, x) for x in rec["elementi"] if x in U and x != u)
    for a in A:
        rec = leggi_utente(cfg, "followers", a)
        if rec and rec["stato"] == "ok":
            archi.update((x, a) for x in rec["elementi"] if x in U and x != a)

    def interazioni(nome):
        coppie = set()
        for u in utenti:
            rec = leggi_utente(cfg, nome, u)
            if rec and rec["stato"] == "ok":
                for v in rec["elementi"]:
                    vv = video.get(v["id"])
                    if vv and vv["username"] != u:
                        coppie.add((u, v["id"]))
        return sorted(coppie, key=lambda p: (video[p[1]]["create_time"], p))

    ordinati = sorted(video.values(), key=lambda v: (v["create_time"], str(v["id"])))
    # hashtag.csv è solo descrittivo: gli hashtag della query e i più frequenti tra gli altri
    freq = Counter(h for v in ordinati for h in set(v["hashtag_names"]))
    q = cfg["hashtag_query"]
    altri = [h for h, _ in freq.most_common() if h not in set(q)][:cfg["max_hashtag_altro"]]
    per_freq = lambda tags: sorted(tags, key=lambda h: (-freq[h], h))

    conteggio_video = Counter(v["username"] for v in ordinati)
    stato = lambda nome, u: (leggi_utente(cfg, nome, u) or {}).get("stato", "non_scaricato")
    n = {
        "utenti": scrivi_csv(out / "utenti.csv", ["user_id", "ruolo", "n_video"],
                             ((u, "autore" if u in set(A) else "espansione", conteggio_video[u]) for u in utenti)),
        "follow": scrivi_csv(out / "follow.csv", ["follower_id", "followed_id"], sorted(archi)),
        "video": scrivi_csv(out / "video.csv",
                            ["video_id", "author_id", "published_at", "hashtag_names", "region_code",
                             "view_count", "like_count", "share_count", "comment_count"],
                            ((v["id"], v["username"], iso(v["create_time"]), "|".join(v["hashtag_names"]),
                              v.get("region_code", ""), v.get("view_count", ""), v.get("like_count", ""),
                              v.get("share_count", ""), v.get("comment_count", "")) for v in ordinati)),
        "video_hashtag": scrivi_csv(out / "video_hashtag.csv", ["video_id", "hashtag"],
                                    ((v["id"], h) for v in ordinati for h in v["hashtag_names"])),
        "hashtag": scrivi_csv(out / "hashtag.csv", ["hashtag", "category", "n_video"],
                              [(h, c, freq[h]) for c, tags in (("query", per_freq(q)), ("altro", altri))
                               for h in tags]),
        "like": scrivi_csv(out / "like.csv", ["user_id", "video_id", "liked_at", "orario_approssimato"],
                           ((u, v, iso(video[v]["create_time"]), 1) for u, v in interazioni("liked"))),
        "repost": scrivi_csv(out / "repost.csv", ["user_id", "video_id", "reposted_at", "orario_approssimato"],
                             ((u, v, iso(video[v]["create_time"]), 1) for u, v in interazioni("reposted"))),
        "copertura": scrivi_csv(out / "copertura.csv",
                                ["user_id", "ruolo", "following", "followers", "liked", "reposted"],
                                ((u, "autore" if u in set(A) else "espansione", stato("following", u),
                                  stato("followers", u) if u in set(A) else "non_richiesto",
                                  stato("liked", u), stato("reposted", u)) for u in utenti)),
    }
    riepilogo = {"creato_utc": ora_utc(), "periodo": [cfg["start_date"], cfg["end_date"]],
                 "hashtag_query": cfg["hashtag_query"], "righe": n,
                 "espansione": {"attiva": cfg["espansione"]["attiva"], **parametri_espansione(cfg)},
                 "interazioni": {"anche_espansione": cfg["interazioni_anche_espansione"],
                                 "max_utenti": cfg.get("max_utenti_interazioni"),
                                 "seme": cfg["seme_interazioni"]},
                 "note": ["video raccolti solo per hashtag_query: gli altri hashtag sono informativi",
                          "like/repost: liked_at e reposted_at = ora di pubblicazione del video "
                          "(l'API non fornisce l'ora dell'interazione)",
                          "user_id = username TikTok in minuscolo"]}
    scrivi_atomico(out / "riepilogo_raccolta.json", json.dumps(riepilogo, indent=2, ensure_ascii=False))
    print(f"[csv] scritti in {out}: " + ", ".join(f"{k} {v}" for k, v in n.items()))
    return n


# --- stato ---------------------------------------------------------------------------------
def fase_stato(cfg) -> None:
    fatte, tot = finestre_completate(cfg)
    print(f"Finestre video: {fatte}/{tot}")
    A, E = utenti_rete(cfg) if fatte else ([], [])
    I = utenti_interazioni(cfg) if fatte else []
    print(f"Autori: {len(A)}   utenti di espansione: {len(E)}   utenti per like/repost: {len(I)}")
    gruppi = {"following": A + E, "followers": A, "liked": I, "reposted": I}
    for nome, us in gruppi.items():
        stati = Counter((leggi_utente(cfg, nome, u) or {}).get("stato", "da_fare") for u in us)
        print(f"  {nome:<10} " + ", ".join(f"{k} {v}" for k, v in sorted(stati.items())))
    q = Quota(cfg["_quota"], cfg)
    print(f"Quota usata oggi ({Quota.oggi()} UTC): generale {q.usate('generale')}/{q.limiti['generale']}, "
          f"follow {q.usate('follow')}/{q.limiti['follow']}")


# --- main -------------------------------------------------------------------------------------
def main(argv=None, session=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("fase", choices=["video", "rete", "interazioni", "csv", "tutto", "stato"])
    p.add_argument("--config", type=Path, default=Path(__file__).with_name("config_estrazione.json"))
    p.add_argument("--dry-run", action="store_true", help="mostra le query video senza chiamare l'API")
    p.add_argument("--riprova-errori", action="store_true", help="riscarica gli utenti 'non_disponibile'")
    p.add_argument("--max-utenti", type=int, help="usa solo i primi N autori (per una prova)")
    a = p.parse_args(argv)
    try:
        cfg = carica_config(a.config, {"max_utenti_prova": a.max_utenti})
        if a.dry_run:
            for x, y in finestre(cfg["_inizio"], cfg["_fine"], int(cfg["giorni_per_finestra"])):
                print(json.dumps({"query": query_video(cfg), "start_date": x, "end_date": y,
                                  "max_count": 100, "is_random": False}, ensure_ascii=False))
            print("Anteprima: nessuna chiamata API.")
            return 0
        if a.fase == "stato":
            fase_stato(cfg)
            return 0
        if a.fase == "csv":
            fase_csv(cfg)
            return 0
        cfg["_lavoro"].mkdir(parents=True, exist_ok=True)
        carica_env(cfg["_base"] / ".env")
        key, secret = os.getenv("TIKTOK_CLIENT_KEY"), os.getenv("TIKTOK_CLIENT_SECRET")
        if not key or not secret:
            raise ValueError("Mancano TIKTOK_CLIENT_KEY e TIKTOK_CLIENT_SECRET nel file .env")
        client = Client(key, secret, Quota(cfg["_quota"], cfg), cfg["pausa_secondi"], session)
        if a.fase in ("video", "tutto"):
            fase_video(cfg, client)
        if a.fase in ("rete", "tutto"):
            fase_rete(cfg, client, a.riprova_errori)
        if a.fase in ("interazioni", "tutto"):
            fase_interazioni(cfg, client, a.riprova_errori)
        if a.fase == "tutto":
            fase_csv(cfg)
        print("Fatto.")
        return 0
    except QuotaEsaurita as e:
        print(f"Stop: {e}. Il lavoro fatto è salvato: rilanciare lo stesso comando dopo "
              "la mezzanotte UTC (in Italia l'1:00, o le 2:00 con l'ora legale).", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("Interrotto: il lavoro salvato fin qui verrà ripreso al prossimo avvio.", file=sys.stderr)
        return 130
    except (ValueError, KeyError, OSError, RuntimeError, ErroreAPI, ImportError) as e:
        print(f"Errore: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
