# Fuel prices

`fuel.yml` runs every six hours. It fetches the price list of every UK filling station, makes one small file of it (`fuel.py`) and puts it in the
release `fuel-latest`. Phones fetch the whole file, so nobody learns where a driver is.

- Source: the government's Fuel Finder scheme, by way of <https://fuelpricetoday.co.uk/data>. No key and no account.
- Contains public sector information licensed under the Open Government Licence v3.0. Data via fuelpricetoday.co.uk.
- If the source is down or looks wrong (fewer than 6,000 stations), nothing is published. The app stops showing prices that are more than two days old.
