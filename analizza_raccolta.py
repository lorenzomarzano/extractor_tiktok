"""Diagnostica della raccolta TikTok: NON chiama l'API, non consuma quota.

Legge i file già scaricati da estrai_tiktok.py (stessa configurazione) e risponde a:
  1. quanti video e autori ci sono, giorno per giorno (+ grafico);
  2. quanto pesa ogni hashtag della query (cosa si perde togliendolo);
  3. quanti video pubblica ogni autore;
  4. quanti autori resterebbero spostando start_date;
  5. quanto costano following/followers e cosa cambia con max_pagine_follow più basso.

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


# --- 5. costo della rete ----------------------------------------------------------------------
def sezione_rete(cfg, video, out) -> None:
    titolo("5. Costo di following / followers")
    A = et.autori(cfg)
    S = set(A)
    utile = cfg["limite_follow_giornaliero"] - cfg["riserva_quota"]
    righe_csv = []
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
        mancanti = len(A) - len(scaricati) - non_disp
        print(f"\n[{nome}] autori scaricati: {len(scaricati)}   non disponibili: {non_disp}   "
              f"da fare: {mancanti}")
        if not scaricati:
            print("  ancora nessun dato: impossibile stimare.")
            continue

        lunghezze = sorted(len(r["elementi"]) for _, r in scaricati)
        q = lambda p: lunghezze[min(len(lunghezze) - 1, int(p * len(lunghezze)))]
        troncati = sum(1 for _, r in scaricati if not r.get("completo", True))
        print(f"  account per lista: mediana {q(0.5)}, 75% {q(0.75)}, 90% {q(0.9)}, max {lunghezze[-1]}")
        print(f"  liste troncate al tetto attuale ({cfg['max_pagine_follow']} pagine): {troncati}")

        # andamento lungo l'ordine degli autori (lo script parte dai più attivi)
        blocchi = defaultdict(list)
        for rango, r in scaricati:
            blocchi[rango // 2500].append(max(1, math.ceil(len(r["elementi"]) / 100)))
        print("  pagine medie per autore, per posizione nell'elenco:")
        for b in sorted(blocchi):
            print(f"    autori {b * 2500 + 1:>6}-{(b + 1) * 2500:<6} {sum(blocchi[b]) / len(blocchi[b]):5.1f}"
                  f"  (su {len(blocchi[b])} scaricati)")
        ultimi = [max(1, math.ceil(len(r["elementi"]) / 100)) for _, r in scaricati[-1000:]]

        print(f"  {'tetto pagine':<14}{'pag./autore':>12}{'giorni per i mancanti':>24}{'legami persi':>15}")
        for tetto in TETTI:
            pagine = [min(tetto, max(1, math.ceil(len(r["elementi"]) / 100))) for _, r in scaricati]
            media_recenti = sum(min(tetto, p) for p in ultimi) / len(ultimi)
            giorni_rest = mancanti * media_recenti / utile
            # legami verso altri autori che cadrebbero oltre il tetto (sulle liste già scaricate)
            tot, persi = 0, 0
            for _, r in scaricati:
                for pos, x in enumerate(r["elementi"]):
                    if x in S:
                        tot += 1
                        persi += pos >= tetto * 100
            frac = persi / tot if tot else 0.0
            nota = " (attuale)" if tetto == cfg["max_pagine_follow"] else ""
            print(f"  {str(tetto) + nota:<14}{sum(pagine) / len(pagine):>12.1f}{giorni_rest:>24.1f}{frac:>14.1%}")
            righe_csv.append((nome, tetto, round(sum(pagine) / len(pagine), 2), round(media_recenti, 2),
                              mancanti, round(giorni_rest, 1), tot, persi))
        print("  giorni stimati con la media degli ultimi 1000 autori scaricati; 'legami persi' = legami\n"
              "  verso altri autori che si trovano oltre il tetto nelle liste già scaricate (stima per\n"
              "  eccesso: molti si recuperano dalla lista followers dell'altro autore).")
    if righe_csv:
        scrivi(out / "costo_rete.csv",
               ["lista", "tetto_pagine", "pagine_medie", "pagine_medie_ultimi_1000", "autori_mancanti",
                "giorni_stimati", "legami_verso_autori", "legami_persi"], righe_csv)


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
    sezione_rete(cfg, video, out)
    print(f"\nFile salvati in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
