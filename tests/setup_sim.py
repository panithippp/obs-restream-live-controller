import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""Create a compressed-timeline sim data dir: night T = now + LEAD seconds."""
import sys, os, json, time, shutil, datetime
sys.path.insert(0, _R('app'))
import common, catalog
D = sys.argv[1]; LEAD = int(sys.argv[2]) if len(sys.argv) > 2 else 40
shutil.rmtree(D, ignore_errors=True); common.set_data_dir(D)
media = D + '_media'; shutil.rmtree(media, ignore_errors=True)
os.makedirs(f'{media}/VDO/690320 FRI x'); os.makedirs(f'{media}/Cover')
open(f'{media}/VDO/690320 FRI x/RERUN690320 FRI ตัวอย่างหัวข้อ ก 1H20M.mp4', 'wb').write(b'0' * 1000)
open(f'{media}/Cover/RERUN690320 FRI ตัวอย่างหัวข้อ ก.jpg', 'wb').write(b'0')
os.makedirs(f'{media}/Backup'); open(f'{media}/Backup/RERUN690320 copy.mp4', 'wb').write(b'0' * 999)  # duplicate, different size
shutil.copy(os.environ.get('STREAM_LIST_XLSX') or _R('tests', 'fixtures', 'sample_stream_list.xlsx'), f'{D}/stream_list.xlsx')
cfg = common.deep_merge(common.DEFAULT_CONFIG, {
    'host_name': 'sim-host', 'host_role': 'active', 'token_refresher': True, 'global_dry_run': False,
    'api': {'port': 18765},
    'timing': {'tick_s': 2, 'arm_ticks': 3, 'token_refresh_before_s': 30, 'obs_setup_before_s': 25, 'text_before_s': 25,
               'preflight_before_s': 15, 'vdo_after_s': 25, 'force_on_after_s': 15, 'share_partial_after_s': 20,
               'links_giveup_after_s': 60, 'hold_s': 8, 'stop_after_off_s': 6, 'recheck_after_stop_s': 4,
               'token_refresh_before_end_s': 10, 'start_late_limit_s': 120, 'channel_poll_live_s': 2}})
cfg['obs']['quit_at_end'] = False
common.save_config(cfg)
catalog.save_locations([
    {'priority': '1', 'label': 'sim videos', 'path': f'{media}/VDO', 'host': 'any', 'kind': 'video', 'enabled': '1'},
    {'priority': '2', 'label': 'sim backup', 'path': f'{media}/Backup', 'host': 'any', 'kind': 'video', 'enabled': '1'},
    {'priority': '1', 'label': 'sim covers', 'path': f'{media}/Cover', 'host': 'any', 'kind': 'cover', 'enabled': '1'}])
T = time.time() + LEAD
d = datetime.datetime.fromtimestamp(T, common.BKK)
tom = (d + datetime.timedelta(days=1)).date().isoformat()
catalog.save_plan([
    {'date': d.date().isoformat(), 'start': d.strftime('%H:%M:%S'), 'code': '691125', 'tape_code': '690320', 'enabled': '1', 'dry_run': '0'},
    {'date': tom, 'start': '20:55', 'tape_code': '690327', 'enabled': '1', 'dry_run': '1'}])
open(f'{D}/webhook_url', 'w').write('http://127.0.0.1:18799/hook')
open(f'{D}/webhook_secret', 'w').write('test-secret-123')
print('T =', d.strftime('%H:%M:%S'))
