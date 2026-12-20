# WooCommerce variation recovery

![A fictional WooCommerce lamp returns to its original price of 42 dollars and seven units after database restore.](evidence/cover.png)

## Buyer summary

I tested a bulk price, tax and stock update on a disposable WooCommerce catalog and verified each SKU, variation ID and displayed price against independent expected results. A staged write rolled back, an identical replay made no second change, and a conflicting replay was rejected. Restoring the whole database returned the original storefront prices and stock, with a pixel comparison against the original screenshot.

![Three storefront screenshots show the selected Slate Desk lamp at $42.00 and 7 units, then $47.63 and 4 units, then the original price and stock after restore.](evidence/woocommerce-variation-recovery.png)

## Five-minute review

1. Open [the comparison](evidence/review.html) and check the selected **Slate / Desk** variation. Its ID matches across [baseline](evidence/before.png), [changed storefront](evidence/after.png) and [restored storefront](evidence/restored.png).
2. In [the JSON results](evidence/verified.json), compare the four SKU rows and the unrelated Cove Cable Tray to the hand-authored [expected catalog](fixtures/expected.json). Check Moss / Tall has zero units after the update.
3. Inspect the database verification and pixel results. The test modified a separate option and table row and added a table after backup. Restore reverted those changes and the batch, and a fresh full dump matched the backup hash.

## Reproduce

The fixture uses the pinned [WordPress official image](https://hub.docker.com/_/wordpress), [MariaDB official image](https://hub.docker.com/_/mariadb) and [WooCommerce 10.4.3](https://downloads.wordpress.org/plugin/woocommerce.10.4.3.zip) from WordPress.org. See the exact image digests and plug-in archive SHA-256 in [run_lab.py](run_lab.py). Verify the plug-in contents using [WordPress.org checksums](https://downloads.wordpress.org/plugin-checksums/woocommerce/10.4.3.json). The runner rejects any different ZIP hash.

On a host with Docker Desktop's local desktop-linux context, install Python 3.11+, Node, Playwright for Chromium and Pillow in your own development environment if needed. Pull the two exact official image references from the source file before starting if they are absent locally. The harness never pulls images. To use an existing local browser, set CHROMIUM_EXECUTABLE and PLAYWRIGHT_MODULE as optional environment variables.

```text
python -B -m unittest -v
python -B run_lab.py --name wcvar-lab-0123456789ab --scratch /new/scratch/folder --plugin /local/woocommerce.10.4.3.zip
python -B build_evidence.py /new/scratch/folder /new/evidence/folder
node capture_board.cjs /new/evidence/folder/review.html /new/evidence/folder/report.png
```

Use a fresh 12-hex suffix and a new scratch directory for each run. The integration run creates an isolated Docker network with no published container ports. A read-only host loopback relay forwards GET/HEAD requests to the fixture's Apache server. The runner removes the two containers and network with its exact fixture label on normal exit. After an interrupted outer process, use `python -B run_lab.py --cleanup --name <same-fixture-name>` to remove only those resources.

[batch.json](fixtures/batch.json) is the proposed batch. [store.php](store.php) uses WooCommerce product and tax write APIs, validates the prior state and holds the batch and receipt in one MariaDB transaction. [run_lab.py](run_lab.py) tests a duplicate SKU, a failure after a real staged variation write, same-payload replay, conflicting replay, an unchanged control product and a whole-database restore. It also drives Playwright against the actual native WooCommerce variation form. [build_evidence.py](build_evidence.py) compares screenshot pixels and copies only validated evidence.

## Scope

The demo uses fictional products and example tax rates. It checks one catalog update on one store with serialized maintenance, one replay ID and documentable input restrictions. It does not exercise real orders, checkout, payment, tax compliance, object caching, concurrent admins, remote backup storage, host migration or media backups. The dump covers the entire fixture database, including the two independent canaries, and discards later database changes on restore. Media files are held unchanged in the same temporary WordPress container throughout this test. Restoring a production site requires separate handling for media, configuration, dynamic transactions and retention.
