"""Diagnostica della raccolta TikTok: NON chiama l'API, non consuma quota.

Legge i file già scaricati da estrai_tiktok.py (stessa configurazione) e risponde a:
  1. quanti video e autori ci sono, giorno per giorno (+ grafico);
  2. quanto pesa ogni hashtag della query (cosa si perde togliendolo);
  3. quanti video pubblica ogni autore;
  4. quanti autori resterebbero spostando start_date;
  5. quanto costano following/followers e cosa cambia con max_pagine_follow più basso;
  6. quanti suscettibili si possono aggiungere e che quota di attivi avrebbe la rete;
  7. quanti giorni di quota mancano in tutto (rete + like/repost) con il config attuale.

Uso (nella cartella di estrai_tiktok.py):
    python analizza_raccolta.py
    python analizza_raccolta.py --config config_estrazione.json

Risultati: a schermo e in <cartella_lavoro>/diagnostica/ (CSV + grafico PNG).
Dipendenze: nessuna oltre a estrai_tiktok.py; matplotlib solo per il grafico (facoltativo).
"""
from __future__ import annotations

import argparse
import csv
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import estrai_tiktok as et

TETTI = [5, 10, 20, 50]          # valori di max_pagine_follow da confrontare


def giorno(ts) -> str:
    return datetime.fromtimestamp(int(ts), timezone.utc).date().isoformat()


def scrivi(percorso: Path, intestazione, righe) -> None:
    with percorso.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(intestazione)
        w.writerows(righe)


def titolo(t: str) -> None:
    print(f"\n=== {t} " + "=" * max(0, 70 - len(t)))


# --- 1. video per giorno ------------------------------------------------------------
def sezione_video(cfg, video, out) -> None:
    titolo("1. Video e autori")
    autori = {v["username"] for v in video.values()}
    print(f"Video raccolti: {len(video)}   autori distinti: {len(autori)}   "
          f"periodo: {cfg['start_date']} -> {cfg['end_date']}")

    per_giorno, autori_giorno, nuovi = Counter(), defaultdict(set), Counter()
    primo = {}
    for v in sorted(video.values(), key=lambda v: v["create_time"]):
        g = giorno(v["create_time"])
        per_giorno[g] += 1
        autori_giorno[g].add(v["username"])
        if v["username"] not in primo:
            primo[v["username"]] = g
            nuovi[g] += 1
    giorni, d = [], cfg["_inizio"]
    while d <= cfg["_fine"]:
        giorni.append(d.isoformat())
        d += timedelta(days=1)
    righe = [(g, per_giorno[g], len(autori_giorno[g]), nuovi[g]) for g in giorni]
    scrivi(out / "video_per_giorno.csv", ["giorno", "video", "autori_attivi", "nuovi_autori"], righe)

    top = sorted(righe, key=lambda r: -r[1])[:5]
    print("Giorni con più video: " + ", ".join(f"{g} ({n})" for g, n, _, _ in top))
    grafico(giorni, [r[1] for r in righe], cfg, out)


def grafico(giorni, valori, cfg, out) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
    except ImportError:
        print("(matplotlib non installato: grafico saltato, i dati sono in video_per_giorno.csv)")
        return
    x = [datetime.fromisoformat(g) for g in giorni]
    testo, griglia, linea = "#2B2D42", "#E4E4EA", "#C8243A"
    fig, ax = plt.subplots(figsize=(10, 4), dpi=150)
    ax.plot(x, valori, color=linea, linewidth=2, solid_capstyle="round")
    ax.set_title("Video raccolti per giorno", loc="left", fontsize=13, color=testo, fontweight="bold")
    ax.set_ylabel("video", color=testo)
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", color=griglia, linewidth=0.8)
    ax.set_axisbelow(True)
    for lato in ("top", "right", "left"):
        ax.spines[lato].set_visible(False)
    ax.spines["bottom"].set_color(griglia)
    ax.tick_params(colors=testo, length=0)
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO, interval=2))
    mesi = "gen feb mar apr mag giu lug ago set ott nov dic".split()
    data_it = lambda d: f"{d.day} {mesi[d.month - 1]}"
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: data_it(mdates.num2date(v))))
    i = max(range(len(valori)), key=valori.__getitem__) if valori else None
    if i is not None and valori[i] > 0:
        ax.set_ylim(top=valori[i] * 1.18)
        ax.annotate(f"picco: {valori[i]} video il {data_it(x[i])}", (x[i], valori[i]), xytext=(10, 6),
                    textcoords="offset points", fontsize=9, color=testo, va="bottom",
                    bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none"))
    regioni = ", ".join(cfg["region_code"]) or "tutte le regioni"
    fig.text(0.01, 0.01, f"Video con almeno un hashtag della query, {regioni}. Fonte: TikTok Research API.",
             fontsize=8, color="#5C6378")
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(out / "video_per_giorno.png")
    plt.close(fig)
    print(f"Grafico: {out / 'video_per_giorno.png'}")


# --- 2. hashtag della query ---------------------------------------------------------------
def sezione_hashtag(cfg, video, out) -> None:
    titolo("2. Hashtag della query")
    q = cfg["hashtag_query"]
    tag_video = {k: set(v["hashtag_names"]) & set(q) for k, v in video.items()}
    autore = {k: v["username"] for k, v in video.items()}
    tutti_autori = set(autore.values())
    righe = []
    for h in q:
        con = [k for k, t in tag_video.items() if h in t]
        solo = [k for k in con if tag_video[k] == {h}]
        # autori che sparirebbero togliendo h: tutti i loro video hanno solo h tra quelli della query
        restano = {autore[k] for k, t in tag_video.items() if t - {h}}
        persi = len(tutti_autori - restano)
        righe.append((h, len(con), len({autore[k] for k in con}), len(solo), persi))
    righe.sort(key=lambda r: -r[1])
    scrivi(out / "hashtag_query.csv",
           ["hashtag", "video", "autori", "video_solo_questo", "autori_persi_se_tolto"], righe)
    print(f"{'hashtag':<22}{'video':>8}{'autori':>9}{'solo questo':>13}{'autori persi se tolto':>24}")
    for h, nv, na, ns, npers in righe:
        print(f"{h:<22}{nv:>8}{na:>9}{ns:>13}{npers:>24}")
    print("'solo questo' = video raccolti unicamente grazie a quell'hashtag.")


# --- 3. video per autore ----------------------------------------------------------------
def sezione_autori(video) -> None:
    titolo("3. Video per autore")
    conta = Counter(v["username"] for v in video.values())
    if not conta:
        print("Nessun autore.")
        return
    fasce = [("1 video", 1, 1), ("2 video", 2, 2), ("3-5 video", 3, 5), ("6-20 video", 6, 20), ("> 20 video", 21, 10**9)]
    for nome, a, b in fasce:
        n = sum(1 for c in conta.values() if a <= c <= b)
        print(f"{nome:<12}{n:>8} autori ({n / len(conta):.0%})")
    top = conta.most_common(5)
    print("Più attivi: " + ", ".join(f"{u} ({c})" for u, c in top))


# --- 4. scenari di periodo -----------------------------------------------------------------
def sezione_periodo(cfg, video, out) -> None:
    titolo("4. Se spostassi start_date")
    righe = []
    for a, _ in et.finestre(cfg["_inizio"], cfg["_fine"], int(cfg["giorni_per_finestra"])):
        inizio = datetime.strptime(a, "%Y%m%d").replace(tzinfo=timezone.utc)
        dentro = [v for v in video.values() if v["create_time"] >= inizio.timestamp()]
        righe.append((inizio.date().isoformat(), len(dentro), len({v["username"] for v in dentro})))
    scrivi(out / "scenari_periodo.csv", ["start_date", "video", "autori"], righe)
    print(f"{'start_date':<14}{'video':>9}{'autori':>9}")
    for r in righe:
        print(f"{r[0]:<14}{r[1]:>9}{r[2]:>9}")
    print("Queste date coincidono con l'inizio delle finestre già scaricate: usarle non\n"
          "fa riscaricare nessun video (end_date invariata).")


# --- 5. costo della rete degli autori ---------------------------------------------------------
def pagine(n: int) -> int:
    return max(1, math.ceil(n / 100))


def sezione_rete(cfg, out) -> dict:
    """Costo di following/followers degli autori. Restituisce, per ogni lista, le richieste
    stimate che mancano con il tetto attuale (per il riepilogo della sezione 7)."""
    titolo("5. Costo di following / followers degli autori")
    A = et.autori(cfg)
    S = set(A)
    utile = cfg["limite_follow_giornaliero"] - cfg["riserva_quota"]
    attuale = int(cfg["max_pagine_follow"])
    righe_csv, mancano = [], {}
    for nome in ("following", "followers"):
        scaricati, non_disp = [], 0
        for rango, u in enumerate(A):
            rec = et.leggi_utente(cfg, nome, u)
            if rec is None:
                continue
            if rec.get("stato") != "ok":
                non_disp += 1
                continue
            scaricati.append((rango, rec))
        da_fare = len(A) - len(scaricati) - non_disp
        print(f"\n[{nome}] autori scaricati: {len(scaricati)}   non disponibili: {non_disp}   da fare: {da_fare}")
        if not scaricati:
            print("  ancora nessun dato: impossibile stimare.")
            mancano[nome] = {"utenti": da_fare, "pagine_medie": None}
            continue

        lunghezze = sorted(len(r["elementi"]) for _, r in scaricati)
        q = lambda p: lunghezze[min(len(lunghezze) - 1, int(p * len(lunghezze)))]
        troncate = [r for _, r in scaricati if not r.get("completo", True)]
        # tetto usato al momento del download: le liste troncate si fermano lì
        tetto_scarico = max((pagine(len(r["elementi"])) for r in troncate), default=None)
        print(f"  account per lista: mediana {q(0.5)}, 75% {q(0.75)}, 90% {q(0.9)}, max {lunghezze[-1]}")
        print(f"  liste troncate: {len(troncate)}"
              + (f" (scaricate con tetto {tetto_scarico} pagine)" if tetto_scarico else " (tutte complete)"))

        blocchi = defaultdict(list)
        for rango, r in scaricati:
            blocchi[rango // 2500].append(pagine(len(r["elementi"])))
        print("  pagine medie per autore, per posizione nell'elenco (lo script parte dai più attivi):")
        for b in sorted(blocchi):
            print(f"    autori {b * 2500 + 1:>6}-{(b + 1) * 2500:<6} {sum(blocchi[b]) / len(blocchi[b]):5.1f}"
                  f"  (su {len(blocchi[b])} scaricati)")
        ultimi = [pagine(len(r["elementi"])) for _, r in scaricati[-1000:]]

        print(f"  {'tetto pagine':<14}{'pag./autore':>12}{'giorni per i mancanti':>24}{'legami persi':>15}")
        for tetto in sorted(set(TETTI + [attuale])):
            nota = " (attuale)" if tetto == attuale else ""
            if tetto_scarico and tetto > tetto_scarico:
                print(f"  {str(tetto) + nota:<14}{'non stimabile: liste scaricate con tetto ' + str(tetto_scarico):>51}")
                continue
            pag = [min(tetto, pagine(len(r["elementi"]))) for _, r in scaricati]
            media_recenti = sum(min(tetto, p) for p in ultimi) / len(ultimi)
            giorni_rest = da_fare * media_recenti / utile
            tot = persi = 0
            for _, r in scaricati:
                for pos, x in enumerate(r["elementi"]):
                    if x in S:
                        tot += 1
                        persi += pos >= tetto * 100
            frac = persi / tot if tot else 0.0
            print(f"  {str(tetto) + nota:<14}{sum(pag) / len(pag):>12.1f}{giorni_rest:>24.1f}{frac:>14.1%}")
            righe_csv.append((nome, tetto, round(sum(pag) / len(pag), 2), round(media_recenti, 2),
                              da_fare, round(giorni_rest, 1), tot, persi))
            if tetto == attuale:
                mancano[nome] = {"utenti": da_fare, "pagine_medie": media_recenti}
        if nome not in mancano:      # tetto attuale più alto di quello usato: stima per difetto
            mancano[nome] = {"utenti": da_fare, "pagine_medie": sum(ultimi) / len(ultimi), "per_difetto": True}
        print("  giorni stimati con la media degli ultimi 1000 autori scaricati; 'legami persi' = legami\n"
              "  verso altri autori oltre il tetto nelle liste già scaricate (stima per eccesso: molti si\n"
              "  recuperano dalla lista dell'altro autore).")
    if righe_csv:
        scrivi(out / "costo_rete.csv",
               ["lista", "tetto_pagine", "pagine_medie", "pagine_medie_ultimi_1000", "autori_mancanti",
                "giorni_stimati", "legami_verso_autori", "legami_persi"], righe_csv)
    return mancano


# --- 6. anteprima dell'espansione -------------------------------------------------------------
QUOTA_CAMPIONE = 0.02      # frazione di candidati esaminata (stima, per non saturare la memoria)
SCENARI_MAX_UTENTI = [5000, 10000, 20000, 30000, 50000]


def sezione_espansione(cfg, out) -> dict:
    """Quanti suscettibili si potrebbero aggiungere e quanto pesano gli attivi nella rete.
    Si esamina un sottoinsieme casuale fisso dei candidati (QUOTA_CAMPIONE) e si riporta
    in scala: le proporzioni per livello di esposizione sono stime, non conteggi."""
    titolo("6. Anteprima dell'espansione (suscettibili)")
    e = cfg["espansione"]
    A = et.autori(cfg)
    S = set(A)
    liste = ("followers",) if e["direzione"] == "followers" else ("following", "followers")
    print(f"Parametri: direzione {e['direzione']}, min_autori_collegati {e['min_autori_collegati']}, "
          f"criterio {e['criterio']}, max_utenti {e['max_utenti']}")
    autori_letti = {n: 0 for n in liste}
    conta = Counter()
    for nome in liste:
        for a in A:
            rec = et.leggi_utente(cfg, nome, a)
            if not rec or rec.get("stato") != "ok":
                continue
            autori_letti[nome] += 1
            for x in set(rec["elementi"]):
                if x and x not in S and et.chiave_casuale("anteprima", x) < QUOTA_CAMPIONE:
                    conta[x] += 1
    if not any(autori_letti.values()):
        print("Ancora nessuna lista " + " / ".join(liste) + " degli autori: impossibile stimare.")
        return {"candidati": None}
    parziale = any(autori_letti[n] < len(A) for n in liste)
    k = int(e["min_autori_collegati"])
    idonei = [c for c in conta.values() if c >= k]
    candidati = round(len(idonei) / QUOTA_CAMPIONE)
    print(f"Liste lette: " + ", ".join(f"{n} di {autori_letti[n]}/{len(A)} autori" for n in liste))
    print(f"Candidati idonei stimati (collegati ad almeno {k} autori): ~{candidati:,}".replace(",", "."))
    if parziale:
        print("  (provvisorio: non tutte le liste degli autori sono scaricate, quindi sono sottostimati)")
    if idonei:
        fasce = Counter(min(c, 5) for c in idonei)
        print("Autori collegati per candidato (come apparirebbe un campione casuale):")
        for c in sorted(fasce):
            print(f"  {('5+' if c == 5 else str(c)):<4}{fasce[c] / len(idonei):>7.0%}")
        if e["criterio"] == "piu_collegati":
            print("  Nota: con criterio \"piu_collegati\" si prendono invece i candidati più collegati.")

    scenari = sorted(set(SCENARI_MAX_UTENTI + [int(e["max_utenti"])]))
    righe = []
    print(f"\n{'max_utenti':<16}{'aggiunti':>10}{'rete':>10}{'attivi':>10}")
    for m in scenari:
        aggiunti = min(m, candidati)
        rete = len(A) + aggiunti
        nota = " (attuale)" if m == int(e["max_utenti"]) else ""
        print(f"{str(m) + nota:<16}{aggiunti:>10}{rete:>10}{len(A) / rete:>10.0%}")
        righe.append((m, aggiunti, rete, round(len(A) / rete, 3)))
    scrivi(out / "scenari_espansione.csv", ["max_utenti", "aggiunti", "rete", "quota_attivi"], righe)
    print("'attivi' = quota di autori (adottanti) nella rete. Per distinguere rete ed esterno\n"
          "conviene che restino una minoranza (circa 25-40%).")
    return {"candidati": candidati}


# --- 7. tempi totali che mancano --------------------------------------------------------------
PAGINE_INTERAZIONI_IPOTESI = 1.5     # per lista (like o repost), se non ci sono ancora dati


def sezione_tempi(cfg, rete: dict, esp: dict, out) -> None:
    titolo("7. Quanto manca in tutto (con il config attuale)")
    utile_f = cfg["limite_follow_giornaliero"] - cfg["riserva_quota"]
    utile_g = cfg["limite_generale_giornaliero"] - cfg["riserva_quota"]
    A, E_salvata = et.utenti_rete(cfg)
    righe, ignoti = [], []

    def riga(fase, quota, utenti, pag, nota):
        if pag is None:
            print(f"{fase:<34}{utenti:>9}{'?':>12}{'?':>8}  {nota}")
            righe.append((fase, quota, utenti, "", "", nota))
            ignoti.append(fase)
            return 0.0
        rich = utenti * pag
        giorni = rich / (utile_f if quota == "follow" else utile_g)
        print(f"{fase:<34}{utenti:>9}{round(rich):>12}{giorni:>8.1f}  {nota}")
        righe.append((fase, quota, utenti, round(rich), round(giorni, 1), nota))
        return giorni

    print(f"{'fase':<34}{'utenti':>9}{'richieste':>12}{'giorni':>8}")
    gf = 0.0
    for nome in ("following", "followers"):
        r = rete.get(nome, {"utenti": len(A), "pagine_medie": None})
        nota = "stima per difetto" if r.get("per_difetto") else ("" if r["pagine_medie"] else "nessun dato ancora")
        gf += riga(f"{nome} autori", "follow", r["utenti"], r["pagine_medie"], nota)

    # suscettibili: quanti e quanto costano i loro following
    if cfg["espansione"]["attiva"]:
        n_esp = min(int(cfg["espansione"]["max_utenti"]), esp["candidati"]) if esp.get("candidati") else \
            int(cfg["espansione"]["max_utenti"])
        fatti = [et.leggi_utente(cfg, "following", u) for u in E_salvata]
        fatti = [r for r in fatti if r and r.get("stato") == "ok"]
        tetto = int(cfg["max_pagine_follow"])
        if fatti:
            pag = sum(min(tetto, pagine(len(r["elementi"]))) for r in fatti) / len(fatti)
            nota = f"media su {len(fatti)} suscettibili già scaricati"
        else:
            pag = rete.get("following", {}).get("pagine_medie")
            nota = "ipotesi: come gli autori (probabilmente meno)"
        da_fare = max(0, n_esp - len(fatti))
        gf += riga("following suscettibili", "follow", da_fare, pag, nota)

    # interazioni
    I = et.utenti_interazioni(cfg) if E_salvata or not cfg["interazioni_anche_espansione"] else None
    if I is None:      # espansione non ancora calcolata: stima della dimensione
        tot = len(A) + (n_esp if cfg["espansione"]["attiva"] and cfg["interazioni_anche_espansione"] else 0)
        m = cfg.get("max_utenti_interazioni")
        n_int, gia = (min(int(m), tot) if m else tot), 0
    else:
        n_int = len(I)
        gia = sum(1 for u in I if (et.leggi_utente(cfg, "reposted", u) or {}).get("stato") is not None)
    tetto_i = int(cfg["max_pagine_interazioni"])
    campione_pag = []
    for nome in ("liked", "reposted"):
        cart = cfg["_lavoro"] / "grezzi" / nome
        for f in list(cart.glob("*.json"))[:3000] if cart.exists() else []:
            r = et.leggi_json(f)
            if r and r.get("stato") == "ok":
                campione_pag.append(min(tetto_i, pagine(len(r["elementi"]))))
    if campione_pag:
        pag_i = 2 * sum(campione_pag) / len(campione_pag)
        nota = f"media su {len(campione_pag)} liste già scaricate"
    else:
        pag_i = 2 * PAGINE_INTERAZIONI_IPOTESI
        nota = f"ipotesi: {PAGINE_INTERAZIONI_IPOTESI} pagine per lista (minimo 1)"
    gg = riga("like + repost", "generale", max(0, n_int - gia), pag_i, nota)

    almeno = "almeno " if ignoti else ""
    print(f"\nTotale quota follow:    {almeno}~{gf:.0f} giorni")
    print(f"Totale quota generale:  ~{gg:.0f} giorni")
    print("Le due quote sono separate, ma lo script fa le fasi in ordine (prima la rete, poi\n"
          "like e repost): il tempo complessivo è circa la somma.")
    if ignoti:
        print(f"Mancano ancora dati per: {', '.join(ignoti)}. Rilanciare quando ne sono stati scaricati\n"
              "qualche centinaio: la stima diventerà completa.")
    scrivi(out / "tempi_mancanti.csv", ["fase", "quota", "utenti", "richieste", "giorni", "nota"], righe)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, default=Path(et.__file__).with_name("config_estrazione.json"))
    a = p.parse_args(argv)
    cfg = et.carica_config(a.config, {})
    video = et.leggi_video(cfg)
    if not video:
        print("Nessun video scaricato: eseguire prima la fase video.")
        return 1
    out = cfg["_lavoro"] / "diagnostica"
    out.mkdir(parents=True, exist_ok=True)
    sezione_video(cfg, video, out)
    sezione_hashtag(cfg, video, out)
    sezione_autori(video)
    sezione_periodo(cfg, video, out)
    rete = sezione_rete(cfg, out)
    esp = sezione_espansione(cfg, out)
    sezione_tempi(cfg, rete, esp, out)
    print(f"\nFile salvati in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
