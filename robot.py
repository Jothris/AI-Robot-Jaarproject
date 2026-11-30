import json
import urllib.request

print("🤖 Robot gestart!")
print("Typ 'stop' om af te sluiten.")

geschiedenis = [
    {
        "role": "system",
        "content": (
            "Je bent een vriendelijke AI-robot. "
            "Je spreekt Nederlands en geeft duidelijke antwoorden."
        )
    }
]

while True:
    vraag = input("\nJij: ")

    if vraag.lower() == "stop":
        break

    geschiedenis.append({
        "role": "user",
        "content": vraag
    })

    gegevens = json.dumps({
        "model": "llama3.2:1b",
        "messages": geschiedenis,
        "stream": False
    }).encode("utf-8")

    verzoek = urllib.request.Request(
        "http://localhost:11434/api/chat",
        data=gegevens,
        headers={"Content-Type": "application/json"}
    )

    try:
        with urllib.request.urlopen(verzoek) as antwoord:
            resultaat = json.load(antwoord)

        tekst = resultaat["message"]["content"]
        print("\n🤖 Robot:", tekst)

        geschiedenis.append({
            "role": "assistant",
            "content": tekst
        })

    except Exception as fout:
        print("Er ging iets mis:", fout)
        geschiedenis.pop()
