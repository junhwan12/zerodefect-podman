"""DEV timer entry point. Without --apply only summarize the read-only plan."""
import argparse
import json
import os

import db
import retention_policy as policy


def run(apply):
    for var, root in [('FOLDER_INPUT_ROOT', '/folder-input'),
                      ('INSPECTION_IMAGE_ROOT', '/inspection-images')]:
        if os.getenv(var) != root or not os.path.ismount(root):
            raise RuntimeError('missing mount')
    with db.connect_db() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        plan = policy.report(conn)
    kinds = ('input', 'copy')
    print(json.dumps({'dry_run': str(plan['observed_at']), **{
        k: {p: plan[k][p] for p in ('count', 'bytes', 'held')} for k in kinds
    }}), flush=True)
    if not apply:
        return 0
    totals = {}
    for kind in kinds:
        stats = totals[kind] = dict(removed=0, protected=sum(plan[kind]['held'].values()),
                                    failed=0, bytes=0)
        for item in plan[kind]['candidates']:
            try:
                with db.connect_db() as conn:
                    removed = policy.apply_one(conn, kind, item['id'])
            except Exception as exc:
                stats['failed'] += 1
                print(kind, item['id'], type(exc).__name__, flush=True)
                continue
            if removed:
                stats['removed'] += 1
                stats['bytes'] += item['bytes']
            else:
                stats['protected'] += 1
    print(json.dumps({'result': totals}), flush=True)
    return int(any(s['failed'] for s in totals.values()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    try:
        raise SystemExit(run(parser.parse_args().apply))
    except Exception as error:
        print('batch aborted', type(error).__name__, flush=True)
        raise SystemExit(1)
