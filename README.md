# Estrattore TikTok Research API → CSV

`estrai_tiktok.py` scarica dalla TikTok Research API i dati che servono al modello ad agenti della tesi e li salva negli stessi CSV usati da `abm.py`, `statistiche.py` e `calibrazione_bayesflow.py`:

- i video di protesta (raccolti per hashtag);
- la rete di follow tra chi li pubblica;
- i like e i repost su quei video.

La raccolta si svolge in più giorni, perché l'API concede un numero limitato di richieste al giorno. Lo script salva ogni passo e, quando lo rilanci, riparte da dove si era fermato.

---

## 1. Requisiti

- Python 3.9 o successivo
- La libreria `requests`:
  ```
  pip install requests
  ```
- Credenziali della Research API (client key e client secret) di un progetto approvato

## 2. Preparazione

Metti questi tre file nella stessa cartella:

```
cartella_estrazione/
├── estrai_tiktok.py
├── config_estrazione.json
└── .env
```

Il file `.env` contiene le credenziali, una per riga:

```
TIKTOK_CLIENT_KEY=la_tua_client_key
TIKTOK_CLIENT_SECRET=il_tuo_client_secret
```

> Non condividere il file `.env` e non caricarlo su GitHub. Se usi git, aggiungi `.env` al file `.gitignore`.

## 3. Configurazione (`config_estrazione.json`)

| Campo                               | Significato                                                                                                                                                                                                                                                      | Esempio                            |
| ----------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------- |
| `start_date`, `end_date`        | Periodo da raccogliere, estremi inclusi (date UTC, formato `AAAA-MM-GG`). `end_date` deve essere di almeno 2–3 giorni fa: l'API mostra i video nuovi fino a 48 ore dopo la pubblicazione.                                                                   | `"2026-10-01"`, `"2026-11-15"` |
| `hashtag_query`                   | Hashtag della protesta. Un video viene raccolto se e solo se ne ha almeno uno. Il `#` e le maiuscole non contano. Gli altri hashtag del video (anche #fyp, #perte…) restano nei CSV come informazione, ma non decidono nulla.                                 | `["sciopero", "corteo"]`         |
| `region_code`                     | Paesi da cui sono stati pubblicati i video. Lista vuota = tutti i paesi.                                                                                                                                                                                         | `["IT"]`                         |
| `giorni_per_finestra`             | Il periodo viene diviso in blocchi di questa durata (da 1 a 30 giorni). Con blocchi più piccoli si perde meno lavoro se la quota finisce a metà.                                                                                                               | `7`                              |
| `espansione.attiva`               | Aggiunge alla rete utenti che non hanno pubblicato video di protesta (vedi §5).                                                                                                                                                                                 | `true`                           |
| `espansione.min_autori_collegati` | Un utente viene aggiunto se segue, o è seguito da, almeno questo numero di autori.                                                                                                                                                                              | `2`                              |
| `espansione.max_utenti`           | Numero massimo di utenti aggiunti. Si tengono i più collegati.                                                                                                                                                                                                  | `2000`                           |
| `interazioni_anche_espansione`    | Scarica like e repost anche degli utenti aggiunti, non solo degli autori.                                                                                                                                                                                        | `true`                           |
| `max_pagine_follow`               | Pagine da 100 account per utente e per direzione (following/followers). Serve a limitare i profili enormi.                                                                                                                                                       | `50`                             |
| `max_pagine_interazioni`          | Pagine da 100 video per utente, sia per i like sia per i repost.                                                                                                                                                                                                 | `10`                             |
| `limite_generale_giornaliero`     | Quota giornaliera dell'API per video, like e repost.                                                                                                                                                                                                             | `1000`                           |
| `limite_follow_giornaliero`       | Quota giornaliera dell'API per following e followers.                                                                                                                                                                                                            | `20000`                          |
| `riserva_quota`                   | Richieste lasciate libere ogni giorno per sicurezza.                                                                                                                                                                                                             | `20`                             |
| `pausa_secondi`                   | Attesa tra una richiesta e l'altra.                                                                                                                                                                                                                              | `1.0`                            |
| `cartella_lavoro`                 | Dove vanno le risposte grezze e lo stato della raccolta.                                                                                                                                                                                                         | `"raccolta"`                     |
| `cartella_csv`                    | Dove vanno i CSV finali.                                                                                                                                                                                                                                         | `"dati_reali"`                   |
| `file_quota`                      | File in cui contare le richieste del giorno. Se fai più raccolte con le stesse chiavi (es. un paese per configurazione), indica in tutte lo stesso file, così la quota viene contata una volta sola. Se manca, si usa `quota.json` nella cartella di lavoro. | `"quota_condivisa.json"`         |

Altri parametri facoltativi: `max_errori_consecutivi` (25) e `max_hashtag_altro` (50, quanti hashtag non della query elencare in `hashtag.csv`).

> La voce `hashtag_generici` delle versioni precedenti non serve più: se è ancora nella configurazione viene ignorata (lo script lo segnala con una nota).

## 4. Uso

Tutti i comandi si lanciano dalla cartella dello script. Se il file di configurazione ha un altro nome o si trova altrove, aggiungi `--config percorso/del/file.json`.

```bash
# 1. Controlla le query senza usare quota (nessuna chiamata all'API)
python estrai_tiktok.py video --dry-run

# 2. Prova piccola: solo i primi 10 autori
python estrai_tiktok.py tutto --max-utenti 10

# 3. Raccolta completa (rilanciare lo stesso comando ogni giorno finché non scrive "Fatto.")
python estrai_tiktok.py tutto

# Avanzamento e quota usata oggi
python estrai_tiktok.py stato

# Ricostruisce i CSV con i dati scaricati finora (nessuna chiamata all'API)
python estrai_tiktok.py csv
```

> **Dopo la prova (passo 2):** la prova usa le stesse cartelle della raccolta vera. Prima di lanciare la raccolta completa, cancella `raccolta/espansione.json` e la cartella `dati_reali/`, oppure fai la prova con una `cartella_lavoro` diversa.

### Quando la quota finisce

Lo script si ferma con il messaggio `Stop: quota giornaliera ... raggiunta` (codice di uscita 3). Tutto quello che ha scaricato resta salvato. Rilancia **lo stesso comando** dopo la mezzanotte UTC, cioè all'1:00 in Italia (alle 2:00 con l'ora legale).

Lo script conta solo le richieste fatte da lui stesso. Se nello stesso giorno usi le credenziali anche con altri programmi, abbassa `limite_generale_giornaliero` di conseguenza.

### Opzioni

| Opzione              | Effetto                                                 |
| -------------------- | ------------------------------------------------------- |
| `--dry-run`        | Mostra le query sui video senza chiamare l'API          |
| `--max-utenti N`   | Considera solo i primi N autori (per fare prove)        |
| `--riprova-errori` | Scarica di nuovo gli utenti segnati `non_disponibile` |
| `--config FILE`    | Usa un altro file di configurazione                     |

## 5. Le quattro fasi

`tutto` le esegue in questo ordine. Ognuna si può anche lanciare da sola.

1. **`video`**: interroga l'endpoint dei video un blocco di date alla volta. Vengono tenuti i video con almeno un hashtag della query. Se la quota finisce a metà di un blocco, quel blocco viene rifatto per intero al giro successivo.
2. **`rete`**: per ogni autore scarica chi segue (*following*) e da chi è seguito (*followers*).
   Se l'espansione è attiva, aggiunge anche i non-autori collegati ad almeno `min_autori_collegati` autori, e di loro scarica chi seguono. Questi utenti sono i "suscettibili" del modello: senza di loro nella rete ci sarebbero solo utenti già attivi e `frazione_adottanti` varrebbe sempre 1.
   L'elenco degli utenti aggiunti viene salvato in `raccolta/espansione.json` e ricalcolato solo se cambia il numero di autori.
3. **`interazioni`**: per ogni utente della rete scarica i video a cui ha messo like e quelli che ha ripostato. Poi tiene solo quelli raccolti nella fase 1.
4. **`csv`**: costruisce i file finali (§6).

### Struttura della cartella di lavoro

```
raccolta/
├── quota.json                 richieste usate per giorno UTC
├── espansione.json            utenti aggiunti alla rete
└── grezzi/
    ├── video/AAAAMMGG_AAAAMMGG.jsonl   un file per blocco di date
    ├── following/<username>.json
    ├── followers/<username>.json
    ├── liked/<username>.json
    └── reposted/<username>.json
```

Ogni file per utente contiene un campo `stato`:

- `ok`: dati scaricati;
- `non_disponibile`: lista privata, account inesistente o altro errore dell'API. Il codice d'errore è salvato nel file.

## 6. File prodotti (`dati_reali/`)

| File                        | Colonne                                                                                                                                               | Note                                                                                                                                                                                  |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `utenti.csv`              | `user_id`, `ruolo`, `n_video`                                                                                                                   | `user_id` = username in minuscolo; `ruolo` = `autore` o `espansione`                                                                                                          |
| `follow.csv`              | `follower_id`, `followed_id`                                                                                                                      | Solo i legami tra utenti di `utenti.csv`                                                                                                                                            |
| `video.csv`               | `video_id`, `author_id`, `published_at`, `hashtag_names`, `region_code`, `view_count`, `like_count`, `share_count`, `comment_count` | `published_at` in ISO 8601 UTC; hashtag separati da `\|`                                                                                                                           |
| `video_hashtag.csv`       | `video_id`, `hashtag`                                                                                                                             | Una riga per ogni coppia video–hashtag                                                                                                                                               |
| `hashtag.csv`             | `hashtag`, `category`, `n_video`                                                                                                                | Solo descrittivo (l'ABM non lo legge). Categorie `query` (tutti gli hashtag della query) e `altro` (i `max_hashtag_altro` più frequenti tra gli altri), ordinate per frequenza |
| `like.csv`                | `user_id`, `video_id`, `liked_at`, `orario_approssimato`                                                                                      | `liked_at` = ora di pubblicazione del video (vedi §7)                                                                                                                              |
| `repost.csv`              | `user_id`, `video_id`, `reposted_at`, `orario_approssimato`                                                                                   | Come sopra                                                                                                                                                                            |
| `copertura.csv`           | `user_id`, `ruolo`, `following`, `followers`, `liked`, `reposted`                                                                         | Stato del download per ogni utente; lo legge `statistiche.py`                                                                                                                       |
| `riepilogo_raccolta.json` | —                                                                                                                                                    | Periodo, hashtag, numero di righe, note                                                                                                                                               |

Per usare questi dati nel modello, imposta in `abm.py`:

```python
DATI = ROOT / "dati_reali"
```

Imposta anche `CONFIG["T"]` alla durata del periodo raccolto, in ore e multiplo di 6. I video pubblicati oltre `T` vengono esclusi da `statistiche.py`.

## 7. Limiti dei dati (da citare nella tesi)

- **Orario di like e repost.** L'API indica *quali* video un utente ha messo tra i like o ripostato, ma non *quando*. L'unico orario disponibile è quello di pubblicazione del video (`create_time`), che è quindi usato come approssimazione. `statistiche.py` (versione 2) applica la stessa approssimazione alle simulazioni, così dati e modello restano confrontabili.
- **Liste private.** Gli utenti che nascondono i like o i follow risultano `non_disponibile` in `copertura.csv`. `statistiche.py` toglie le interazioni di questi utenti anche dalle simulazioni.
- **Identificativi.** L'API non fornisce un id numerico stabile per gli utenti: si usa lo username, che l'utente può cambiare nel tempo.
- **Copertura della rete.** I legami tra due utenti aggiunti con l'espansione si vedono solo se la lista dei seguiti di almeno uno dei due è pubblica. I profili con moltissimi follower sono troncati a `max_pagine_follow` × 100 account.
- **Ritardi dell'API.** I video nuovi possono comparire nella ricerca fino a 48 ore dopo la pubblicazione, e i conteggi (visualizzazioni, like) fino a 10 giorni dopo.
- **Like scaricati.** L'elenco dei like si ferma quando un'intera pagina contiene solo video pubblicati prima di `start_date`, perché l'API ordina i like per data del video. L'elenco dei repost si scarica fino a `max_pagine_interazioni`.

## 8. Quanto tempo serve

| Fase        | Quota                  | Costo indicativo                                     |
| ----------- | ---------------------- | ---------------------------------------------------- |
| video       | generale (1000/giorno) | ≥ 1 richiesta per blocco di date + 1 ogni 100 video |
| rete        | follow (20.000/giorno) | ≥ 2 richieste per autore + 1 per utente aggiunto    |
| interazioni | generale (1000/giorno) | ≥ 2 richieste per utente della rete                 |

Esempio: con 300 autori e 1000 utenti aggiunti, le interazioni costano almeno 2600 richieste, cioè circa 3 giorni di quota. Per fare prima:

- riduci `espansione.max_utenti`;
- oppure imposta `interazioni_anche_espansione: false`. In questo caso gli utenti aggiunti avranno like e repost non osservati, e `statistiche.py` ne tiene conto.

## 9. Problemi frequenti

| Messaggio                                            | Cosa fare                                                                                                                 |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `Mancano TIKTOK_CLIENT_KEY e TIKTOK_CLIENT_SECRET` | Controlla che `.env` sia nella cartella della configurazione e che i nomi delle variabili siano esatti                  |
| `Autenticazione fallita`                           | Credenziali sbagliate o progetto Research API non ancora approvato                                                        |
| `end_date deve essere nel passato`                 | Usa una data di almeno 2–3 giorni fa                                                                                     |
| `Stop: quota giornaliera ...`                      | Normale: rilancia lo stesso comando dopo la mezzanotte UTC                                                                |
| `N errori di fila con codice ...`                  | Probabile problema generale (permessi, parametri). Leggi il codice d'errore, correggi e rilancia con `--riprova-errori` |
| `paginazione bloccata`                             | Problema temporaneo dell'API: rilancia; se si ripete, riduci `giorni_per_finestra`                                      |
| `Nessun autore`                                    | La fase video non ha trovato video: controlla hashtag, periodo e `region_code` con `--dry-run`                        |

Per errori dell'API non chiari, il `log_id` riportato nel messaggio serve se scrivi al supporto TikTok (Research-API@tiktok.com).
