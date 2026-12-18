<?php
declare(strict_types=1);

if (PHP_SAPI !== 'cli' || !is_file('/tmp/juicer-owned-store')) {
    exit(65);
}

$juicer_action = $argv[1] ?? '';
$juicer_data = json_decode(stream_get_contents(STDIN) ?: '{}', true, 512, JSON_THROW_ON_ERROR);
if ($juicer_action === 'install') {
    define('WP_INSTALLING', true);
    $_SERVER['HTTP_HOST'] = parse_url($juicer_data['origin'], PHP_URL_HOST) . ':' . parse_url($juicer_data['origin'], PHP_URL_PORT);
    $_SERVER['REQUEST_URI'] = '/';
}
require '/var/www/html/wp-load.php';

function must($condition, string $reason): void {
    if (!$condition) {
        throw new RuntimeException($reason);
    }
}

function option(string $key, $value): void {
    update_option($key, $value);
}

function money(int $cents): string {
    return sprintf('%d.%02d', intdiv($cents, 100), $cents % 100);
}

function cents($value): int {
    return (int) round((float) $value * 100);
}

function availability(WC_Product $product, int $stock): void {
    $product->set_manage_stock(true);
    $product->set_stock_quantity($stock);
    $product->set_stock_status($stock > 0 ? 'instock' : 'outofstock');
}

function price(WC_Product $product, int $value): void {
    $product->set_regular_price(money($value));
    $product->set_price(money($value));
}

function checked_product(string $sku): WC_Product {
    $id = wc_get_product_id_by_sku($sku);
    $item = wc_get_product($id);
    must($id && $item, 'expected_product_missing');
    return $item;
}

function marker(string $operation): void {
    must(get_option('juicer_fixture_store') === 'variation-recovery', 'wrong_store_marker');
    must(defined('WP_HTTP_BLOCK_EXTERNAL') && WP_HTTP_BLOCK_EXTERNAL, 'external_http_not_blocked');
}

function seed(array $data): array {
    global $wpdb;
    marker('seed');
    must(!wc_get_product_id_by_sku($data['product']['sku']), 'catalog_already_seeded');
    option('woocommerce_default_country', 'US:OR');
    option('woocommerce_currency', 'USD');
    option('woocommerce_calc_taxes', 'yes');
    option('woocommerce_prices_include_tax', 'no');
    option('woocommerce_tax_display_shop', 'incl');
    option('woocommerce_tax_based_on', 'base');
    option('woocommerce_default_customer_address', 'base');
    option('woocommerce_stock_format', '');
    option('woocommerce_coming_soon', 'no');
    option('woocommerce_store_pages_only', 'no');
    switch_theme('fixture-goods');

    $p = $data['product'];
    $product = new WC_Product_Variable();
    $product->set_name($p['name']);
    $product->set_sku($p['sku']);
    $product->set_status('publish');
    $product->set_short_description($p['description']);
    $product->set_description($p['description']);
    $attributes = array();
    foreach (array('Finish' => $p['finishes'], 'Height' => $p['heights']) as $label => $choices) {
        $attr = new WC_Product_Attribute();
        $attr->set_name($label);
        $attr->set_options($choices);
        $attr->set_position(count($attributes));
        $attr->set_visible(true);
        $attr->set_variation(true);
        $attributes[] = $attr;
    }
    $product->set_attributes($attributes);
    $product_id = $product->save();
    must($product_id > 0, 'seed_parent_failed');

    if (is_file('/tmp/arc-lamp.png')) {
        $uploads = wp_upload_bits('arc-lamp.png', null, file_get_contents('/tmp/arc-lamp.png'));
        must(empty($uploads['error']), 'fixture_image_copy_failed');
        $attachment = wp_insert_attachment(array('post_mime_type'=>'image/png', 'post_title'=>'Arc Desk Lamp',
            'post_status'=>'inherit', 'guid'=>$uploads['url']), $uploads['file'], $product_id, true);
        must(!is_wp_error($attachment) && $attachment > 0, 'image_attachment_failed');
        update_post_meta($attachment, '_wp_attachment_image_alt', 'Original illustration of the fictional Arc Desk Lamp');
        $product->set_image_id($attachment);
        $product->save();
    }
    foreach ($p['variations'] as $row) {
        $variation = new WC_Product_Variation();
        $variation->set_parent_id($product_id);
        $variation->set_attributes(array('finish'=>$row['finish'],'height'=>$row['height']));
        $variation->set_sku($row['sku']);
        $variation->set_status('publish');
        $variation->set_tax_status('taxable');
        $variation->set_tax_class('');
        price($variation, $row['price_cents']);
        availability($variation, $row['stock']);
        must($variation->save() > 0, 'seed_variation_failed');
    }

    $control = new WC_Product_Simple();
    $control->set_name($data['control']['name']);
    $control->set_status('publish');
    $control->set_sku($data['control']['sku']);
    $control->set_short_description($data['control']['description']);
    $control->set_tax_status('none');
    price($control, $data['control']['price_cents']);
    availability($control, $data['control']['stock']);
    must($control->save() > 0, 'seed_control_failed');

    $tax_id = WC_Tax::_insert_tax_rate(array(
        'tax_rate_country'=>'US', 'tax_rate_state'=>'OR', 'tax_rate'=>money($data['tax_rate_bp']),
        'tax_rate_name'=>'Oregon fixture', 'tax_rate_priority'=>1, 'tax_rate_compound'=>0,
        'tax_rate_shipping'=>0, 'tax_rate_order'=>0, 'tax_rate_class'=>'',
    ));
    must($tax_id > 0, 'seed_tax_failed');
    option('juicer_fixture_rate', $tax_id);
    option('juicer_fixture_canary', 'baseline');
    must($wpdb->query("CREATE TABLE {$wpdb->prefix}fixture_batches (batch_id varchar(80) PRIMARY KEY, fingerprint varchar(64) NOT NULL) ENGINE=InnoDB") !== false, 'seed_ledger_failed');
    must($wpdb->query("CREATE TABLE {$wpdb->prefix}fixture_canary (id integer PRIMARY KEY, note varchar(80) NOT NULL) ENGINE=InnoDB") !== false, 'seed_canary_failed');
    must($wpdb->query("INSERT INTO {$wpdb->prefix}fixture_canary VALUES (1, 'baseline')") === 1, 'seed_canary_insert_failed');
    WC_Product_Variable::sync($product_id);
    wc_delete_product_transients($product_id);
    return array('product_id'=>$product_id,'control_id'=>$control->get_id());
}

function snapshot(): array {
    global $wpdb;
    marker('snapshot');
    $parent = checked_product('ARC-LAMP');
    $control = checked_product('COVE-TRAY');
    $variants = array();
    foreach ($parent->get_children() as $id) {
        $item = wc_get_product($id);
        $attrs = $item->get_attributes();
        $variants[$item->get_sku()] = array(
            'id'=>$id,'parent_id'=>$item->get_parent_id(),'sku'=>$item->get_sku(),
            'finish'=>$attrs['finish'],'height'=>$attrs['height'],
            'regular_cents'=>cents($item->get_regular_price()),
            'display_cents'=>cents(wc_get_price_including_tax($item)),
            'stock'=>$item->get_stock_quantity(),'stock_status'=>$item->get_stock_status(),
        );
    }
    ksort($variants);
    $rate = $wpdb->get_row($wpdb->prepare(
        "SELECT tax_rate,tax_rate_country,tax_rate_state FROM {$wpdb->prefix}woocommerce_tax_rates WHERE tax_rate_id=%d",
        (int) get_option('juicer_fixture_rate')), ARRAY_A);
    must(is_array($rate), 'fixture_rate_missing');
    return array(
        'versions'=>array('wordpress'=>get_bloginfo('version'),'woocommerce'=>WC_VERSION),
        'product_id'=>$parent->get_id(), 'variation_rows'=>array_values($variants),
        'tax_bp'=>cents($rate['tax_rate']), 'tax_region'=>$rate['tax_rate_country'] . ':' . $rate['tax_rate_state'],
        'control'=>array('id'=>$control->get_id(),'sku'=>$control->get_sku(),
            'regular_cents'=>cents($control->get_regular_price()),'display_cents'=>cents(wc_get_price_including_tax($control)),
            'stock'=>$control->get_stock_quantity(),'stock_status'=>$control->get_stock_status(),'tax_status'=>$control->get_tax_status()),
        'receipt_count'=>(int) $wpdb->get_var("SELECT COUNT(*) FROM {$wpdb->prefix}fixture_batches"),
        'canary_option'=>get_option('juicer_fixture_canary'),
        'canary_row'=>$wpdb->get_var("SELECT note FROM {$wpdb->prefix}fixture_canary WHERE id=1"),
    );
}

function batch(array $input, bool $fault): array {
    global $wpdb;
    marker('batch');
    $id = $input['batch_id'] ?? null;
    must(is_string($id) && preg_match('/^[A-Z0-9-]{1,80}$/D', $id) === 1, 'invalid_batch_id');
    $fingerprint = hash('sha256', json_encode($input, JSON_THROW_ON_ERROR));
    $ledger = $wpdb->prefix . 'fixture_batches';
    $seen = $wpdb->get_var($wpdb->prepare("SELECT fingerprint FROM $ledger WHERE batch_id=%s", $id));
    if ($seen !== null) {
        must(hash_equals($seen, $fingerprint), 'conflicting_replay');
        return array('status'=>'already_applied');
    }
    $parent = checked_product('ARC-LAMP');
    must(is_array($input['rows'] ?? null) && count($input['rows']) === count($parent->get_children()), 'wrong_batch_size');
    $state = snapshot();
    must(is_int($input['to_tax_bp']) && $input['to_tax_bp'] >= 0 && $input['to_tax_bp'] < 2000
        && $state['tax_bp'] === $input['from_tax_bp'], 'tax_control_mismatch');

    $variants = array();
    foreach ($input['rows'] as $row) {
        must(!isset($variants[$row['sku']]), 'duplicate_sku');
        $item = checked_product($row['sku']);
        $attrs = $item->get_attributes();
        must($item->is_type('variation') && $item->get_parent_id() === $parent->get_id()
            && ($attrs['finish'] ?? null) === $row['finish'] && ($attrs['height'] ?? null) === $row['height'], 'identity_mismatch');
        must(cents($item->get_regular_price()) === $row['from_cents']
            && $item->get_stock_quantity() === $row['from_stock'], 'prior_value_mismatch');
        must(is_int($row['to_cents']) && $row['to_cents'] > 0 && $row['to_cents'] < 1000000
            && is_int($row['to_stock']) && $row['to_stock'] >= 0 && $row['to_stock'] <= 1000, 'invalid_new_value');
        $variants[$row['sku']] = $item;
    }
    must(!(array_diff($wpdb->get_col('SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()'), array('InnoDB'))),
         'nontransactional_table');
    // Product saves queue a parent write for PHP shutdown. This fixture CLI syncs
    // its parent explicitly inside the transaction so a rollback cannot leak it.
    must(remove_action('shutdown', array(WC_Post_Data::class, 'do_deferred_product_sync'), 10),
         'unsupported_deferred_sync_hook');
    must($wpdb->query('START TRANSACTION') !== false, 'transaction_begin_failed');
    try {
        foreach ($input['rows'] as $index => $row) {
            $item = $variants[$row['sku']];
            price($item, $row['to_cents']);
            availability($item, $row['to_stock']);
            must($item->save() > 0 && !$wpdb->last_error, 'variation_save_failed');
            if ($fault && $index === 0) {
                must(cents(wc_get_product($item->get_id())->get_regular_price()) === $row['to_cents'], 'fault_checkpoint_absent');
                throw new RuntimeException('fixture_interrupt_after_first_staged_variation');
            }
        }
        WC_Tax::_update_tax_rate((int) get_option('juicer_fixture_rate'), array('tax_rate'=>money($input['to_tax_bp'])));
        must(!$wpdb->last_error, 'tax_save_failed');
        WC_Product_Variable::sync($parent->get_id());
        must(!$wpdb->last_error, 'parent_sync_failed');
        wc_delete_product_transients($parent->get_id());
        must($wpdb->insert($ledger, array('batch_id'=>$id,'fingerprint'=>$fingerprint)) === 1, 'ledger_save_failed');
        must($wpdb->query('COMMIT') !== false, 'transaction_commit_failed');
    } catch (Throwable $error) {
        $wpdb->query('ROLLBACK');
        throw $error;
    }
    return array('status'=>'applied','variations'=>count($variants));
}

ob_start();
try {
    switch ($juicer_action) {
        case 'install':
            require_once ABSPATH . 'wp-admin/includes/upgrade.php';
            must(!is_blog_installed(), 'store_already_installed');
            wp_install('Meridian Fixture Goods', 'fixture_admin', 'fixture@example.test', false, '', $juicer_data['password']);
            option('siteurl', $juicer_data['origin']);
            option('home', $juicer_data['origin']);
            option('blog_public', '0');
            option('juicer_fixture_store', 'variation-recovery');
            $result = array('status'=>'installed');
            break;
        case 'activate':
            marker('activate');
            require_once ABSPATH . 'wp-admin/includes/plugin.php';
            $activated = activate_plugin('woocommerce/woocommerce.php');
            must(!is_wp_error($activated), 'woocommerce_activation_failed');
            $result = array('status'=>'activated');
            break;
        case 'seed': $result = seed($juicer_data); break;
        case 'snapshot': $result = snapshot(); break;
        case 'batch': $result = batch($juicer_data, false); break;
        case 'batch-fault': $result = batch($juicer_data, true); break;
        case 'mutate-canary':
            marker('mutate');
            option('juicer_fixture_canary', 'after-backup');
            must($wpdb->query("UPDATE {$wpdb->prefix}fixture_canary SET note='after-backup' WHERE id=1") === 1, 'canary_update_failed');
            must($wpdb->query("CREATE TABLE {$wpdb->prefix}fixture_later_only (id integer PRIMARY KEY) ENGINE=InnoDB") !== false, 'canary_create_failed');
            $result = array('status'=>'mutated');
            break;
        default: throw new RuntimeException('unknown_fixture_action');
    }
    ob_end_clean();
    echo json_encode($result, JSON_THROW_ON_ERROR) . "\n";
} catch (Throwable $error) {
    ob_end_clean();
    echo json_encode(array('error'=>$error->getMessage()), JSON_THROW_ON_ERROR) . "\n";
    exit(2);
}