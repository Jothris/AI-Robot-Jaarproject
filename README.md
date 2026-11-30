# AI-Robot-Jaarproject

Een schoolproject met Raspberry Pi 4, Python en Ollama.

## Huidige werking
- Nederlandstalige gesprekken via de terminal
- Gespreksgeschiedenis bijhouden
- Lokaal AI-model: llama3.2:1b
- Typ `stop` om af te sluiten

## Uitvoeren
Installeer Python 3 en Ollama. Start Ollama indien de service nog niet actief is.

```bash
ollama pull llama3.2:1b
python3 robot.py
```

De code gebruikt de lokale Ollama API op poort 11434. Extra Python-pakketten zijn niet nodig.

Spraak, camera en beweging zijn geplande uitbreidingen.
