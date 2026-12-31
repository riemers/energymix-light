# Grote verbruikers

Brengt alleen de grote stroomverbruikers in huis in kaart: kachels, boilers, oven, wasmachine. Kleine dingen worden weggelaten.

## Gebruik

1. Start de add-on en open **Grote verbruikers** in de zijbalk. De sensoren voor L1, L2 en L3 worden zelf gezocht. Klopt er iets niet, kies ze dan bij **Instellingen**.
2. Hij leest eerst de geschiedenis die Home Assistant nog heeft (standaard 10 dagen), dus er kan meteen al iets staan.
3. Geef gevonden patronen een naam. De voorgestelde namen zijn een gok op basis van vermogen, duur en hoe vaak het voorkomt.

## Een apparaat zelf inleren

Wachten hoeft niet. Druk op **Apparaat inleren**, geef een naam en zet het apparaat twee keer aan en uit. Wacht na elke keer schakelen tot het vakje groen wordt (ongeveer een halve minuut). Staat het apparaat al aan, begin dan met uitzetten.

- Laat andere grote apparaten zo lang met rust.
- Zet een thermostaat op zijn hoogst, anders slaat de kachel zelf af.
- Heeft een kachel meer standen? Leer elke stand apart in met dezelfde naam.
- Een wasmachine of vaatwasser verwarmt pas na een paar minuten. Laat die gewoon draaien en geef het patroon daarna een naam.

## Goed om te weten

- Iets dat altijd aan staat maakt geen sprong en is onzichtbaar tot je het een keer uitzet. Het dashboard laat per fase zien hoeveel er altijd aan staat.
- Twee apparaten met hetzelfde vermogen op dezelfde fase zijn niet uit elkaar te houden.
- Apparaten die hun vermogen traag regelen (sommige warmtepompen) worden niet herkend.
- kWh per dag is een schatting. Alles blijft lokaal in de add-on staan.

## Sensoren

Het beste werkt een sensor per fase in W of kW die elke 1 tot 10 seconden bijwerkt (slimme meter, P1-dongle, energiemeter). Is er ook een teruglevering per fase, dan wordt die er automatisch afgetrokken. Alleen ampères kan ook, maar is veel grover.
