# The ask service

**Ask** in Execute SQL turns a question into SQL, explains a statement and suggests a fix for an error. The program does not hold the API key, because everybody who has the program could take it out. A small service on a server holds it, and every copy of LiteBench asks that service.

    LiteBench  →  https://your-server/ask  →  Claude API

The program sends the question, the SQL and the `CREATE` statements of tables and views. It never sends rows, and it never runs the answer by itself.

## Install

On a server with Debian or Ubuntu whose ports 80 and 443 can be reached:

    scp -r server you@your-server:litebench-ask
    ssh -t you@your-server sudo bash litebench-ask/install.sh ask.example.org

The script asks for the API key (made in the Claude Console), starts the service and prints one line. Save that line as `python/litebench/data/assistant.json` and build the program. Git ignores this file. To try it without building, put it into the settings folder of LiteBench.

A web server that already runs there is not changed: the script prints the lines to add instead.

## Limits

`/etc/litebench-ask.env` holds the settings: `ASK_PER_MINUTE` (one address, 10), `ASK_PER_DAY` (everybody together, 300) and `ASK_MODEL` (`claude-opus-5-6`; this model needs an organization that keeps data for 30 days). After a change: `sudo systemctl restart litebench-ask`. Set a spending limit in the Claude Console as well.

The password in `assistant.json` can be read out of the program. It only keeps strangers away, and the limits hold for everybody who has it. To stop all copies, delete the key in the Console or run `sudo systemctl disable --now litebench-ask`.

## Test

    pip install -r requirements.txt pytest
    python -m pytest test_ask.py
