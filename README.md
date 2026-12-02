# AI-Robot-Jaarproject

Een schoolproject voor 6ADB: een persoonlijke AI-robot op een Raspberry Pi 4 (8 GB RAM), met Python en een lokaal AI-model via Ollama.

## Bestanden

| Bestand | Functie |
| --- | --- |
| `robot.py` | Eerste werkende versie: tekstgesprekken in de terminal. |
| `robot_gui_moderne_bovenbalk.py` | Nieuwste teruggevonden GUI-versie (1 december 2026), met moderne bovenbalk, afgeronde scrollbar en startmenu. |
| `setup_soloist_autostart.sh` | Stelt automatisch starten van de Spotify Soloist-speler bij aanmelden in. |

## Functies van de uitgebreide versie

- Nederlandstalige lokale AI met `llama3.2:1b`.
- Streaming van tekst en korte antwoorden.
- Vlaamse spraakuitvoer via Piper (Nathalie).
- Gespreksgeschiedenis en lokaal opgeslagen feiten.
- Aparte schermen voor de huidige chat, geschiedenis en onthouden feiten.
- Startmenu met muziek, geschiedenis en chat; zwart-witte interface.
- Spotify-bediening, met Soloist als speler op de Raspberry Pi.
- Verzendknop en mogelijkheid om een antwoord te stoppen.

## Uitvoeren op de Raspberry Pi

Gebruik Raspberry Pi OS, Python 3, Ollama en voor de GUI een grafische desktop met Tkinter. Installeer Ollama via de officiële documentatie en zorg dat de lokale service draait.

```bash
ollama pull llama3.2:1b
python3 robot.py
```

Voor de uitgebreide GUI:

```bash
sudo apt install python3-tk ffmpeg
python3 robot_gui_moderne_bovenbalk.py
```

Spraakuitvoer vereist daarnaast Piper in `~/piper-env` en de Vlaamse stem `~/piper-stemmen/nl_BE-nathalie-medium.onnx` met bijbehorende modelconfiguratie. Deze modellen en installatiebestanden zitten niet in de repository. De GUI gebruikt `ffplay` voor audio. De AI-server wordt aangesproken op `http://127.0.0.1:11434/api/chat`.

## Spotify (optioneel)

Configureer je eigen Spotify-app en account via het muziekscherm. De OAuth-redirect in deze code is `http://127.0.0.1:8765/callback`. Voor lokale afspeelbediening moet Soloist al correct geïnstalleerd zijn; het autostartscript verwacht `/usr/local/bin/soloist`.

```bash
bash setup_soloist_autostart.sh
```

Voer het script uit als gewone gebruiker, niet met sudo. Het vraagt zo nodig om je eigen Soloist API-key en bewaart deze lokaal. Spotify kan extra account- en appvoorwaarden stellen.

## Privacy en voortgang

Gesprekken, onthouden feiten, Spotify-tokens en API-sleutels blijven op de Pi. Publiceer die bestanden niet. De eerste terminalversie blijft beschikbaar om de ontwikkeling te tonen.

De uitgebreide functies zijn gebaseerd op de projectgesprekken en de teruggevonden GUI-code. De nieuwste GUI is hier niet opnieuw op de fysieke Pi getest. Spraakinvoer (STT), wakeword, camera, fysieke beweging en verdere integratie zijn niet opgenomen als werkende functies in deze broncode. De aparte autostart van de GUI zelf is niet opgenomen; het meegeleverde script start alleen Soloist.
