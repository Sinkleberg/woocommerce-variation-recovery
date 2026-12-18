"""Exercise an isolated, pinned WordPress site and verify its complete database restore."""

import argparse
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import subprocess
import time
import threading
import urllib.request

ROOT = Path(__file__).resolve().parent
WORDPRESS = "docker.io/library/wordpress@sha256:5d2c212561c4b5442ebc4d98933a9cbadcf3dee8888ed3fd9ed44667c27cc905"
DATABASE = "docker.io/library/mariadb@sha256:d769e37960821dfdcf096954f6e7ac89f747e116c1bba98e48edd265dfc7deae"
PLUGIN_SHA256 = "3b1bbe109a0ab653863a6c8b4ccbdf75c519fd5ebf51151c54b8ca37b325f242"
LABEL = "org.openai.juicer.woocommerce-fixture"
CONTEXT = "desktop-linux"
LOCKDOWN = (
    "define('WP_HTTP_BLOCK_EXTERNAL', true);"
    "define('DISABLE_WP_CRON', true);"
    "define('AUTOMATIC_UPDATER_DISABLED', true);"
    "define('DISALLOW_FILE_MODS', true);"
)
DUMP = (
    'mariadb-dump --user=root --single-transaction --skip-comments --skip-dump-date '
    '--order-by-primary --hex-blob --routines --events --triggers --add-drop-database '
    '--databases "$MARIADB_DATABASE"'
)
AUTH = 'export MYSQL_PWD="$MARIADB_ROOT_PASSWORD"; '
TABLES = (
    "SELECT TABLE_NAME,TABLE_TYPE,ENGINE FROM information_schema.TABLES "
    "WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME"
)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def load(name):
    return json.loads((ROOT / f"fixtures/{name}.json").read_text(encoding="utf-8"))


def invoke(args, *, payload=None, timeout=45, check_exit=True):
    # Keep credentials passed to the disposable containers out of exception and receipt text.
    try:
        call = subprocess.run(args, input=payload, capture_output=True, text=not isinstance(payload, bytes), timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Local command timed out") from None
    if check_exit and call.returncode != 0:
        error = call.stderr.decode("utf-8", errors="replace") if isinstance(call.stderr, bytes) else call.stderr
        raise RuntimeError(f"Local command failed (exit {call.returncode}): {error.strip()[-240:]}")
    return call


class Store:
    def __init__(self, name):
        check(re.fullmatch(r"wcvar-lab-[a-f0-9]{12}", name), "Invalid owned fixture name")
        self.token = name
        self.db = name + "-db"
        self.wp = name + "-wp"
        self.net = name + "-net"
        self.tag = f"{LABEL}={name}"
        self.created = False
        self.relay = None

    def docker(self, *args, **kwargs):
        return invoke(["docker", "--context", CONTEXT, *args], **kwargs)

    def preflight(self):
        active = invoke(["docker", "context", "show"]).stdout.strip()
        check(active == CONTEXT, "Required desktop-linux Docker context unavailable")
        self.docker("image", "inspect", WORDPRESS)
        self.docker("image", "inspect", DATABASE)
        for kind, name in (("container", self.db), ("container", self.wp), ("network", self.net)):
            answer = self.docker(kind, "inspect", name, check_exit=False)
            check(answer.returncode != 0, f"Owned resource name collision: {kind}")

    def wait_for(self, label, probe, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if probe():
                return
            time.sleep(.4)
        raise TimeoutError(label)

    def start(self, plugin):
        self.preflight()
        self.docker("network", "create", "--internal", "--label", self.tag, self.net)
        self.created = True
        root_key, app_key = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.docker("run", "-d", "--pull=never", "--name", self.db, "--label", self.tag,
                    "--network", self.net, "--network-alias", "db", "--cpus", "0.75",
                    "--memory", "704m", "--memory-swap", "704m", "--pids-limit", "120",
                    "--tmpfs", "/var/lib/mysql:rw,nosuid,size=536870912",
                    "--tmpfs", "/tmp:rw,nosuid,size=134217728",
                    "-e", "MARIADB_DATABASE=labstore", "-e", "MARIADB_USER=labapp",
                    "-e", f"MARIADB_PASSWORD={app_key}", "-e", f"MARIADB_ROOT_PASSWORD={root_key}", DATABASE)
        self.docker("run", "-d", "--pull=never", "--name", self.wp, "--label", self.tag,
                    "--network", self.net, "--cpus", "0.8",
                    "--memory", "768m", "--memory-swap", "768m", "--pids-limit", "120",
                    "--tmpfs", "/var/www/html:rw,nosuid,size=536870912",
                    "--tmpfs", "/tmp:rw,nosuid,size=134217728",
                    "-e", "WORDPRESS_DB_HOST=db", "-e", "WORDPRESS_DB_NAME=labstore",
                    "-e", "WORDPRESS_DB_USER=labapp", "-e", f"WORDPRESS_DB_PASSWORD={app_key}",
                    "-e", "WORDPRESS_CONFIG_EXTRA=" + LOCKDOWN, WORDPRESS)
        bindings = json.loads(self.docker("container", "inspect", self.wp, "--format", "{{json .NetworkSettings.Ports}}").stdout)
        check(not any(bindings.values()), "The WordPress container must have no published port")
        attached = json.loads(self.docker("container", "inspect", self.wp, "--format", "{{json .NetworkSettings.Networks}}").stdout)
        check(list(attached) == [self.net], "Unexpected attached networks")
        check(self.docker("network", "inspect", self.net, "--format", "{{.Internal}}").stdout.strip() == "true", "Fixture network is not internal")
        self.wait_for("Database bootstrap", lambda: self.docker(
            "exec", self.db, "mariadb-admin", "--protocol=tcp", "--host=127.0.0.1", "ping",
            check_exit=False).returncode == 0, 90)
        self.wait_for("WordPress files", lambda: self.docker(
            "exec", self.wp, "test", "-f", "/var/www/html/wp-config.php", check_exit=False).returncode == 0, 90)
        self.docker("exec", self.wp, "touch", "/tmp/juicer-owned-store")
        self.put_file(ROOT / "store.php", "/tmp/store.php")
        self.docker("exec", self.wp, "php", "-l", "/tmp/store.php")
        self.put_file(ROOT / "relay.php", "/tmp/relay.php")
        self.docker("exec", self.wp, "php", "-l", "/tmp/relay.php")
        self.start_relay()
        theme = "/var/www/html/wp-content/themes/fixture-goods"
        self.docker("exec", self.wp, "mkdir", theme)
        for path in sorted((ROOT / "theme").iterdir()):
            self.put_file(path, theme + "/" + path.name)
        self.put_file(ROOT / "fixtures/arc-lamp.png", "/tmp/arc-lamp.png")
        self.put_file(plugin, "/tmp/woocommerce.zip")
        self.docker("exec", self.wp, "php", "-r",
                    "$z=new ZipArchive(); if($z->open('/tmp/woocommerce.zip')!==true || "
                    "!$z->extractTo('/var/www/html/wp-content/plugins'))exit(2);", timeout=80)
        check(self.php("install", {"origin": self.origin, "password": secrets.token_urlsafe(24)})["status"] == "installed",
              "WordPress core installation failed")
        self.php("activate")
        self.php("seed", load("catalog"))

    def put_file(self, path, destination):
        self.docker("exec", "-i", self.wp, "sh", "-ceu", 'cat > "$1"', "fixture-path", destination,
                    payload=path.read_bytes(), timeout=45)

    def start_relay(self):
        store = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if (self.headers.get("Host") != store.host or not self.path.startswith("/")
                        or self.path.startswith("//")):
                    self.send_error(400)
                    return
                try:
                    data = json.loads(store.docker(
                        "exec", "-i", store.wp, "php", "/tmp/relay.php",
                        payload=json.dumps({"method": self.command, "path": self.path, "host": store.host}),
                        timeout=20,
                    ).stdout)
                except (RuntimeError, ValueError):
                    self.send_error(502)
                    return
                body = base64.b64decode(data["body"], validate=True)
                self.send_response(data["code"])
                for key, value in data["headers"].items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            do_HEAD = do_GET

            def log_message(self, *_):
                pass

        self.relay = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:" + str(self.relay.server_port)
        self.origin = "http://" + self.host
        threading.Thread(target=self.relay.serve_forever, daemon=True).start()

    def php(self, action, data=None, expected=0):
        result = self.docker("exec", "-i", self.wp, "php", "/tmp/store.php", action,
                             payload=json.dumps(data or {}), check_exit=False, timeout=90)
        if result.returncode != expected:
            # The CLI emits reason codes; suppress command-line arguments and the secret installer payload.
            raise RuntimeError(f"Fixture {action} returned {result.returncode}: {result.stdout.strip()[-240:]} {result.stderr.strip()[-160:]}")
        return json.loads(result.stdout)

    def sql(self, query):
        return self.docker("exec", self.db, "sh", "-ceu", AUTH + 'exec mariadb -uroot -N "$MARIADB_DATABASE" -e "$1"',
                           "query", query).stdout

    def tables(self):
        return sorted(line.split("\t") for line in self.sql(TABLES).splitlines())

    def dbhash(self, structural_only=False):
        pipeline = (
            " >/tmp/fixture-comparison.sql; "
            + ("sed -E 's/ AUTO_INCREMENT=[0-9]+//g' /tmp/fixture-comparison.sql | sha256sum"
               if structural_only else "sha256sum /tmp/fixture-comparison.sql")
        )
        output = self.docker("exec", self.db, "sh", "-ceu", AUTH + DUMP + pipeline).stdout
        return output.split()[0]

    def backup(self):
        output = self.docker("exec", self.db, "sh", "-ceu",
            AUTH + "umask 077; " + DUMP + " >/tmp/fixture-baseline.sql; "
            "sha256sum /tmp/fixture-baseline.sql; wc -c </tmp/fixture-baseline.sql",
        ).stdout.split()
        return {"sha256": output[0], "bytes": int(output[-1])}

    def restore(self):
        self.docker("pause", self.wp)
        try:
            self.docker("exec", self.db, "sh", "-ceu", AUTH + "mariadb --user=root </tmp/fixture-baseline.sql", timeout=90)
        finally:
            self.docker("unpause", self.wp)

    def cleanup(self):
        if self.relay is not None:
            self.relay.shutdown()
            self.relay.server_close()
            self.relay = None
        for name in (self.wp, self.db):
            inspected = self.docker("container", "inspect", name, "--format", "{{json .Config.Labels}}", check_exit=False)
            if inspected.returncode == 0 and json.loads(inspected.stdout).get(LABEL) == self.token:
                if self.docker("container", "inspect", name, "--format", "{{.State.Paused}}").stdout.strip() == "true":
                    self.docker("unpause", name)
                self.docker("rm", "-f", "-v", name)
        inspected = self.docker("network", "inspect", self.net, "--format", "{{json .Labels}}", check_exit=False)
        if inspected.returncode == 0 and json.loads(inspected.stdout).get(LABEL) == self.token:
            self.docker("network", "rm", self.net)


def verify_catalog(snapshot, expected, phase):
    actual = [[row[field] for field in expected["variation_fields"]] for row in snapshot["variation_rows"]]
    check(actual == expected[phase], f"{phase} variation identity, price, tax or stock mismatch: {actual}")
    check(len({row["id"] for row in snapshot["variation_rows"]}) == len(actual), "Duplicate variation IDs")
    check({row["parent_id"] for row in snapshot["variation_rows"]} == {snapshot["product_id"]}, "Variation parent mismatch")
    control = {k: v for k, v in snapshot["control"].items() if k != "id"}
    check(control == expected["control"], "Unrelated control product changed")
    check(sum(row["stock"] for row in snapshot["variation_rows"]) == expected["stock_totals"][phase == "after"],
          f"{phase} quantity total mismatch")
    check(snapshot["tax_region"] == "US:OR", "Unexpected tax region")
    check(snapshot["tax_bp"] == expected["tax_bp"][phase == "after"], f"{phase} tax rate mismatch")


def capture(store, scratch, stage, snapshot):
    result = invoke(["node", str(ROOT / "capture.cjs"), store.origin, str(snapshot["product_id"]),
                     str(scratch / f"{stage}.png"), stage, str(scratch / f"{stage}.json")], timeout=60)
    return json.loads(result.stdout)


def execute(store, plugin, scratch, smoke):
    store.start(plugin)
    expected = load("expected")
    before = store.php("snapshot")
    verify_catalog(before, expected, "before")
    if smoke:
        return before

    url = f"{store.origin}/?post_type=product&p={before['product_id']}"
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with direct.open(url, timeout=15) as response:
        check(response.status == 200 and "Arc Desk Lamp" in response.read().decode("utf-8"), "Real storefront failed")
    captures = {"before": capture(store, scratch, "before", before)}
    original_tables = store.tables()
    backup = store.backup()
    check(len(original_tables) > 20 and store.dbhash() == backup["sha256"], "Could not verify the full backup")
    data_before = store.dbhash(structural_only=True)

    invalid = load("batch")
    invalid["rows"][3]["sku"] = invalid["rows"][0]["sku"]
    check(store.php("batch", invalid, expected=2)["error"] == "duplicate_sku", "Invalid roster accepted")
    changed = store.php("batch-fault", load("batch"), expected=2)
    check(changed.get("error") == "fixture_interrupt_after_first_staged_variation", "Fault did not reach real staged write")
    # Compare every table before another WooCommerce read can regenerate caches.
    check(store.dbhash(structural_only=True) == data_before and store.php("snapshot") == before,
          "Preflight or mid-batch failure left durable changes")

    check(store.php("batch", load("batch")) == {"status":"applied","variations":4}, "Batch did not apply")
    after = store.php("snapshot")
    verify_catalog(after, expected, "after")
    check(after["receipt_count"] == 1 and before["control"] == after["control"], "Batch receipt or control product changed unexpectedly")
    check([row["id"] for row in before["variation_rows"]] == [row["id"] for row in after["variation_rows"]],
          "Bulk update recreated a variation")
    reapply = store.php("batch", load("batch"))
    check(reapply == {"status":"already_applied"} and store.php("snapshot") == after, "Replaying changed the store")
    conflict = load("batch")
    conflict["rows"][0]["to_stock"] = 8
    check(store.php("batch", conflict, expected=2)["error"] == "conflicting_replay" and store.php("snapshot") == after,
          "Changed batch ID did not fail closed")
    captures["after"] = capture(store, scratch, "after", after)

    store.php("mutate-canary")
    changed_tables = store.tables()
    modified = store.php("snapshot")
    check(len(changed_tables) == len(original_tables) + 1 and modified["canary_row"] == modified["canary_option"] == "after-backup",
          "Full-database control did not change")
    store.restore()
    restored_tables = store.tables()
    restored_hash = store.dbhash()
    check(restored_tables == original_tables and restored_hash == backup["sha256"],
          "Restored database table inventory or canonical whole dump differs from the backup")
    restored = store.php("snapshot")
    check(restored == before, "Catalog, tax, ledger or unrelated control does not match the baseline")
    captures["restored"] = capture(store, scratch, "restored", restored)
    for stage in captures:
        data = {"before": before, "after": after, "restored": restored}[stage]
        row = next(row for row in data["variation_rows"] if row["sku"] == "LMP-SL-D")
        check(captures[stage]["selectedId"] == row["id"], f"{stage} page selected a different variation ID")
        check({key: captures[stage][key] for key in ("price", "stock")} == expected["storefront"][stage],
              f"{stage} native WooCommerce view differs from expected: {captures[stage]}")
    return {"versions": before["versions"], "before": before, "after": after, "restored": restored,
            "screens": captures, "backup": backup,
            "whole_database": {"tables": len(original_tables), "tables_after_canary": len(changed_tables),
                               "tables_restored": len(restored_tables), "backup_matches_restored": restored_hash == backup["sha256"],
                               "option_row_and_later_table_reverted": True},
            "checks": {"duplicate_sku_rejected": True, "staged_write_rolled_back": True,
                       "idempotent_batch": True, "conflicting_replay_rejected": True,
                       "unrelated_product_unchanged": True, "variation_ids_unchanged": True}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="unique wcvar-lab- name ending in 12 lowercase hex digits")
    parser.add_argument("--scratch", type=Path, help="new scratch directory for private run artifacts")
    parser.add_argument("--plugin", type=Path, help="checksum-verified official WooCommerce zip")
    parser.add_argument("--cleanup", action="store_true", help="remove only containers and network with this fixture label")
    parser.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    store = Store(args.name)
    if args.cleanup:
        store.cleanup()
        return
    check(args.scratch is not None and args.plugin is not None, "--scratch and --plugin are required")
    with args.plugin.open("rb") as archive:
        check(hashlib.file_digest(archive, "sha256").hexdigest() == PLUGIN_SHA256, "Wrong official WooCommerce archive")
    args.scratch.mkdir()
    scratch = args.scratch.resolve(strict=True)
    try:
        result = execute(store, args.plugin.resolve(strict=True), scratch, args.smoke)
        (scratch / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"passed": True, "versions": result["versions"]}))
    finally:
        if store.created:
            store.cleanup()


if __name__ == "__main__":
    main()