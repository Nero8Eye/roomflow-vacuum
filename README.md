# RoomFlow Vacuum

Raumbasierte Planung für Saugroboter in Home Assistant: Jeder Raum wird einmal pro Rhythmus gereinigt, egal ob durch die
Planung, einen Taster oder die Hersteller-App. Ruhezeiten (z.B. Mittagsschlaf), Anwesenheit und mehrere Roboter und
Geschosse werden berücksichtigt.

## Voraussetzungen

- Home Assistant mit der Aktion `vacuum.clean_area` (Bereichsreinigung) und einem Roboter, dessen Räume den
  Home-Assistant-Bereichen zugeordnet sind (z.B. Roborock).
- Optional: Sensor «Aktueller Raum» des Roboters (Roborock liefert ihn), damit Reinigungen per App oder Taster erkannt werden.

## Installation

### Über HACS (empfohlen)

1. HACS → Menü oben rechts → **Benutzerdefinierte Repositories**.
2. Repository-URL eintragen, Kategorie **Integration**.
3. **RoomFlow Vacuum** installieren und Home Assistant neu starten.
4. Einstellungen → Geräte & Dienste → Integration hinzufügen → **RoomFlow Vacuum**.
5. Im Seitenmenü **RoomFlow Vacuum** öffnen (nur für Administratoren sichtbar).

### Manuell

Ordner `custom_components/roomflow_vacuum` nach `/config/custom_components/roomflow_vacuum` kopieren, Home Assistant
neu starten und weiter wie oben ab Schritt 4.

## Einrichten im Panel

1. **Roboter**: Roboter hinzufügen. Sensor «Aktueller Raum», Karten-Auswahl, Auswahl des Reinigungsmodus und
   Wartungszähler werden vorgeschlagen. Geschosse anhaken und pro Geschoss die Karte wählen.
   «Kann das Geschoss selbst wechseln» nur für Treppensteiger – ohne diese Option reinigt der Roboter nur das Geschoss,
   dessen Karte gerade aktiv ist (z.B. wenn du ihn hinträgst).
2. **Räume**: Räume aktivieren, Rhythmus («alle … Tage», Wochentage), Reinigungsmodus und Reihenfolge festlegen.
   «Name im Roboter» angeben, wenn der Raum in der Roboter-App anders heisst (z.B. «Badezimmer» statt «Badezimmer Klein»).
   Räume, die (noch) nicht befahrbar sind, einfach inaktiv lassen und eine Notiz setzen, z.B. «Schwelle fehlt».
3. **Ruhezeiten**: feste Uhrzeiten oder eine Entität, z.B. den Schlafstatus aus RoomFlow Family. Mit einem
   Prognose-Sensor («Nächster Schlaf») beginnt die Ruhe schon vor dem erwarteten Einschlafen. Pro Ruhezeit wählbar:
   ganzes Haus oder ausgewählte Räume, und was ein laufender Roboter tun soll (zurück zur Station, pausieren und danach
   fortsetzen, weiterreinigen).
4. **Benachrichtigungen**: notify-Dienste (z.B. Companion-App) für Abbrüche, erledigte Reinigungen und Wartung.

## Planung

Pro Roboter umschaltbar (auch über die Entität «Planungsmodus»):

- **Ein Durchgang im Zeitfenster**: Wartet im Zeitfenster, bis alle fälligen Räume lange genug leer sind, und reinigt sie
  dann in einem Durchgang.
- **Raum für Raum, sobald frei**: Reinigt jeden fälligen Raum, sobald er leer ist.
- **Aus**: Nur manuelle Reinigung.

«Anwesenheit ignorieren ab» erzwingt die Reinigung ab einer Uhrzeit, auch wenn jemand da ist. Räume mit
verschiedenen Reinigungsmodi werden in getrennten Durchgängen gereinigt.

Ein Raum gilt als gereinigt, wenn ein Auftrag normal endet oder der Roboter laut Sensor «Aktueller Raum» mindestens
die eingestellte Zeit im Raum war. So zählen auch Reinigungen über die App oder einen Taster.

## Reinigungsdauer und Kalibrierung

- **Kalibrieren** (Knopf im Raum-Editor oder Taste «Kalibrieren» pro Raum): reinigt nur diesen Raum und misst, wie lange
  der Roboter dort aktiv gereinigt hat. Pausen und Moppwaschen an der Station zählen nicht. Der Wert ersetzt die
  bisherigen Werte des Raums für diesen Reinigungsmodus. Abgebrochene Läufe werden verworfen.
- **Lernen**: Jede normal beendete Reinigung (auch über App oder Taster) liefert neue Werte. Gespeichert wird der Median
  der letzten 5 Läufe, getrennt nach Reinigungsmodus.
- **Feste Dauer**: Statt des gelernten Werts kann pro Raum eine Dauer in Minuten eingetragen werden.
- **Erledigt ab**: Ein Raum gilt als gereinigt, sobald der Roboter einen Anteil seiner üblichen Dauer darin war
  (Standard 80 %). Ohne bekannte Dauer gilt die Mindestzeit des Roboters.
- **Vor Ruhezeiten**: Die Planung startet nur Räume, deren Reinigung samt 5 Minuten Reserve vor der nächsten Ruhezeit
  fertig wird (feste Uhrzeiten und Prognosen wie «Nächster Schlaf»). Räume ohne bekannte Dauer zählen mit 10 Minuten.
- Ohne Sensor «Aktueller Raum» wird nur aus Einzelraum-Reinigungen gelernt (gesamte Reinigungszeit).

## Überwachung

- Bestätigt der Roboter den Start nicht, stoppt er kurz nach dem Start oder steht er still, wird nach einer Minute
  ein neuer Versuch mit den noch offenen Räumen gestartet. Danach wird er zur Station geschickt, eine Benachrichtigung
  verschickt und der Roboter als «Problem» markiert, bis er wieder in der Station steht oder das Problem quittiert wird.
- Wartungszähler (Restzeit ≤ 0) erzeugen einmalig eine Benachrichtigung und die Entität «Wartung fällig».

## Entitäten

| Entität | pro |
| --- | --- |
| Schalter «Automatische Planung» | Integration |
| Binärsensor «Ruhezeit» | Integration |
| Sensor «Reinigungsstatus» (mit erwarteter Dauer und Fortschritt), Sensor «Zuletzt gereinigt», Schalter «Heute nicht nötig», Tasten «Jetzt reinigen», «Als gereinigt markieren» und «Kalibrieren» | Raum |
| Sensor «Planung», Auswahl «Planungsmodus», Tasten «Fällige Räume jetzt reinigen» und «Problem quittieren», Binärsensoren «Problem» und «Wartung fällig» | Roboter |

## Aktionen

`roomflow_vacuum.clean_rooms`, `clean_due`, `set_skip`, `mark_cleaned`, `reset_rooms`, `acknowledge`,
`calibrate_room`, `forget_durations`.

Beispiel Hue-Taster:

```yaml
actions:
  - action: roomflow_vacuum.clean_rooms
    data:
      area_id: [kuche, gang_og1, badezimmerog1]
```

## Dashboard-Karte

```yaml
type: custom:roomflow-vacuum-card
title: Saugroboter      # optional
robot: robot_1          # optional: nur Räume dieses Roboters
floor: og1              # optional: nur Räume dieses Geschosses
hide_not_due: true      # optional: nicht fällige Räume ausblenden
show_robots: true       # optional: Roboterzeile mit «Fällige jetzt»
```

## Entwicklung

```bash
pytest -q tests                                     # Planer ohne Home Assistant
pytest -q -c tests_ha/pytest.ini --rootdir . tests_ha  # mit pytest-homeassistant-custom-component
```
