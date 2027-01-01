# Going live: waiting for a ship feed

**Stop here for now (1 January 2027).** The free ship feed this page was written for, aisstream.io, closed for good on 31 December 2026 and gives out no keys. The steps below no longer work for ships.

We checked the free replacement, Open Waters, the next day. It hears about 14 % of the US oil berths our weekly guess needs, and nothing at Corpus Christi or Los Angeles (`results/live/feed_check.txt`). That is too little. **Do not buy a feed until we have checked that it hears those ports.**

## The old steps

About 15 minutes. **You do not need to pay for anything.** Real money stays off the whole time.

## 1. Get the newest version

Open the TankerWatch folder on your computer.
- If you got it with git: run `git pull` there.
- If you downloaded the ZIP: download it again from the green **Code** button on GitHub and unzip it into a new folder. Copy `config.yaml` over from the old folder, if there is one.

## 2. Get the ship key (free)

1. Go to https://aisstream.io and choose **Sign in with GitHub**.
2. Open **API Keys** and press **Create new API key**.
3. Copy the long text. Never paste it in a chat, a comment or an email.

## 3. Start the app

Double-click `run.bat`. The first start takes a few minutes. (Leave the installer alone for now: Windows Defender blocked it, and we have not settled why.)

## 4. Put the key in

1. Open **Connectors**.
2. Open the ship card, paste the key, press **Connect**. It should say **It works**.
3. Press **Use real data**.

## 5. Leave it on

- The app only collects while it runs, so keep the computer on and stop it from going to sleep.
- Ships appear slowly: a tanker shows up after it has said what kind of ship it is. That can take 10 minutes or more.

The weekly ship guess starts by itself. The first one that counts comes about 12 weeks later, so the sooner the app runs, the better.

## Then tell Jeffrey

- Does the ship card say live?
- How many tankers are there after one hour?
- Are there any near Hormuz? The free feed listens from the coast, so the open sea and parts of the Gulf may stay empty. We want to know that before anybody pays for a better feed.

## Nice to have, also free

| Key | What for | Where |
|---|---|---|
| EIA | Official US oil numbers | https://www.eia.gov/opendata/register.php |
| OpenSky | Planes | https://opensky-network.org |
| Alpaca paper | Pretend trades at a real broker | https://alpaca.markets, the **Paper** side |

Oil prices already work without a key. **Do not buy a ship feed yet.** First see what the free one shows for a few days.

Prices seen on 30 December 2026, mostly on comparison sites, so check the seller's own page: MarineTraffic Basic is about $10 a month but follows only about 10 ships on its website. Feeds an app can read cost about $20 to $60 a month and count every ship position. Following every ship on Earth by satellite costs far more.

## If it does not work

- **It says the key is wrong:** make a new one and paste it without spaces.
- **Connected, but no ships after 30 minutes:** run `livecheck.bat` and tell Jeffrey what it says. It never shows your key.

Rehearsed on 30 December with a pretend ship feed (`python tools/rehearse_live.py`). The real feed has not been tried yet, because that needs the key.
