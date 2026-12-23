"""Compare saved Judge0 CE capability metadata with the LMS contract, offline."""

import argparse
import json
import math
import re
from pathlib import Path

NAMES = {'python': 'Python', 'c': 'C', 'cpp': 'C++', 'java': 'Java', 'bash': 'Bash', 'r': 'R', 'scilab': 'Scilab'}
MINIMUM = {
    'max_cpu_time_limit': 5, 'max_wall_time_limit': 7, 'max_memory_limit': 262144,
    'max_max_file_size': 64, 'max_max_processes_and_or_threads': 32, 'max_number_of_runs': 1,
}


class ProfileError(Exception):
    """No operator file contents are included in error messages."""


def unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ProfileError('Duplicate JSON key.')
    return data


def read_json(path):
    limit = 256 * 1024
    try:
        if not path.is_file():
            raise ProfileError('Use a regular JSON file.')
        with path.open('rb') as source:
            raw = source.read(limit + 1)
        if len(raw) > limit:
            raise ProfileError('Metadata file exceeds 256 KiB.')
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object)
    except (OSError, ValueError, RecursionError):
        raise ProfileError('Cannot read the supplied JSON metadata.') from None


def check(languages, config, ids):
    if not isinstance(languages, list) or not isinstance(config, dict) or not isinstance(ids, dict):
        raise ProfileError('Expected a language list and two JSON objects.')
    if not ids or ids.keys() - NAMES.keys():
        raise ProfileError('Map at least one supported language explicitly.')
    if config.get('allow_enable_network') is not False or config.get('enable_network') is not False:
        raise ProfileError('Disable network access and per-request network opt-in at the runner.')
    for setting, minimum in MINIMUM.items():
        value = config.get(setting)
        if type(value) not in (float, int) or (type(value) is float and not math.isfinite(value)) or value < minimum:
            raise ProfileError(f'The runner must support {setting} of at least {minimum}.')
    inventory = {}
    for entry in languages:
        if (not isinstance(entry, dict) or type(entry.get('id')) is not int
                or not isinstance(entry.get('name'), str) or entry['id'] in inventory):
            raise ProfileError('Language inventory contains malformed or duplicate entries.')
        inventory[entry['id']] = entry['name']
    used = set()
    for key, number in ids.items():
        if type(number) is not int or not 1 <= number <= 2**31 - 1 or number in used or number not in inventory:
            raise ProfileError(f'Check the configured ID for {key}.')
        # Compare an operator-selected ID with its advertised name. Never infer an ID.
        if not re.match(re.escape(NAMES[key]) + r'(?:$|\s|\()', inventory[number], re.IGNORECASE):
            raise ProfileError(f'The selected runner entry does not identify {key}.')
        used.add(number)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('languages', type=Path, help='Saved /languages response')
    parser.add_argument('config', type=Path, help='Saved /config_info response')
    parser.add_argument('mapping', type=Path, help='Proposed language ID map')
    args = parser.parse_args()
    try:
        mapping = read_json(args.mapping)
        check(read_json(args.languages), read_json(args.config), mapping)
    except ProfileError as exc:
        parser.error(str(exc))
    print('Compatible advertised settings for ' + ', '.join(sorted(mapping)) + '.')
    print('Offline metadata only. Runtime isolation and execution remain unverified.')


if __name__ == '__main__':
    main()
