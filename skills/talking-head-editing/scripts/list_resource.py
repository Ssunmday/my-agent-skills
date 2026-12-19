#!/usr/bin/env python3
import argparse
import hashlib
import ipaddress
import json
import logging
import math
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

# 口播剪辑本地资源查询：校验发布快照，分页输出资源与可执行的错误建议。
RESOURCE_DIR = Path(__file__).resolve().parents[1] / 'assets' / 'resources'
COLLECTIONS = {
    'bgm': 'bgm', 'sound_effect': 'sound_effects', 'font': 'fonts',
    'word_art': 'word_arts', 'transition': 'transitions', 'lut': 'filters',
    'effect': 'effects', 'enter_animation': 'text_enter_animations',
    'out_animation': 'text_out_animations', 'loop_animation': 'text_loop_animations',
    'hyperframe': 'items',
}
DEFAULT_LIMIT = 20
MAX_LIMIT = 100
MAX_OUTPUT_BYTES = 24000  # 单次 JSON 字节上限，避免大目录挤满工具输出。
MAX_ISSUE_SAMPLES = 5  # 全部坏条目计数，仅保留少量定位样本。
LOGGER = logging.getLogger('TalkingHeadResources')
REPAIR_PACKAGE = '停止重复查询，重新获取完整 Skill 包；维护快照时同步更新文件及清单校验值。'


class ResourceError(Exception):
    """资源错误契约，包含稳定错误码、定位信息和处理建议。"""

    def __init__(self, code, message, suggested_action, details=None):
        super().__init__(message)
        self.payload = {'code': code, 'message': message,
                        'suggested_action': suggested_action, 'retryable': False,
                        'details': details or {}}


class ResourceArgumentParser(argparse.ArgumentParser):
    """将命令行解析失败交给统一 JSON 出口。"""

    def error(self, message):
        raise ResourceError('INVALID_ARGUMENT', '命令参数缺失或无法识别。',
                            '执行 --help 检查选项名称和参数值后重新查询。')


def split_values(values, field):
    """拒绝空列表项，避免意外扩大查询。"""
    result = []
    for value in values:
        parts = [part.strip() for part in value.split(',')]
        if any(not part for part in parts):
            raise ResourceError('INVALID_ARGUMENT', f'{field} 包含空值。',
                                '删除空项，或省略整个选项。', {'field': field})
        result.extend(parts)
    return list(dict.fromkeys(result))


def integer(value, field, minimum, maximum=None):
    """校验分页整数及有效范围。"""
    try:
        if isinstance(value, bool) or not re.fullmatch(r'[0-9]+', str(value)):
            raise ValueError
        number = int(value)
        if number < minimum or (maximum is not None and number > maximum):
            raise ValueError
    except (ValueError, TypeError):
        interval = f'{minimum} 至 {maximum}' if maximum is not None else f'不小于 {minimum}'
        raise ResourceError('INVALID_ARGUMENT', f'{field} 必须是{interval}的整数。',
                            '修正分页参数后重新查询。', {'field': field}) from None
    return number


def read_json(path, checksum=None):
    """区分文件、编码、校验和 JSON 错误。"""
    details = {'file': path.name}
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ResourceError('FILE_NOT_FOUND', '资源文件或清单缺失。', REPAIR_PACKAGE, details) from None
    except PermissionError:
        raise ResourceError('FILE_PERMISSION_DENIED', '无法读取资源文件或清单。',
                            '检查 Skill 目录读取权限后重新查询。', details) from None
    except OSError:
        raise ResourceError('FILE_READ_ERROR', '读取资源文件或清单失败。',
                            '检查文件类型、存储状态与读取权限；恢复后重新查询。', details) from None
    if checksum is not None and hashlib.sha256(raw).hexdigest() != checksum:
        raise ResourceError('SNAPSHOT_HASH_MISMATCH', '资源快照与清单校验值不符。', REPAIR_PACKAGE, details)
    try:
        return json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        raise ResourceError('JSON_INVALID', '文件不是有效的 UTF-8 JSON。', REPAIR_PACKAGE, details) from None


def load_manifest(root):
    """验证快照来源映射的结构。"""
    manifest = read_json(root / 'manifest.json')
    if not isinstance(manifest, dict) or not isinstance(manifest.get('sources'), dict):
        raise ResourceError('MANIFEST_INVALID', '资源清单缺少有效的 sources 对象。', REPAIR_PACKAGE,
                            {'file': 'manifest.json', 'field': 'sources'})
    return manifest['sources']


def read_snapshot(root, filename, sources):
    """校验选中快照的清单和对象结构。"""
    metadata = sources.get(filename)
    checksum = metadata.get('sha256') if isinstance(metadata, dict) else None
    if not isinstance(checksum, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', checksum):
        raise ResourceError('MANIFEST_INVALID', '资源清单缺少有效的快照 SHA-256。', REPAIR_PACKAGE,
                            {'file': filename, 'field': 'sha256'})
    snapshot = read_json(root / filename, checksum.lower())
    if not isinstance(snapshot, dict):
        raise ResourceError('SNAPSHOT_INVALID', '资源快照必须是对象。', REPAIR_PACKAGE, {'file': filename})
    return snapshot


def invalid_resource(field, reason):
    """将坏条目的原因交给目录汇总。"""
    return ResourceError('RESOURCE_INVALID', reason, '修复该资源字段并重新导出快照。', {'field': field})


def valid_url(value, field):
    """校验 HTTP 地址格式，保留完整查询串。"""
    try:
        if not isinstance(value, str) or any(char.isspace() or ord(char) < 32 for char in value):
            raise ValueError
        parsed = urlsplit(value)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or (parsed.port is not None and parsed.port < 1)):
            raise ValueError
        host = parsed.hostname
        try:
            ipaddress.ip_address(host)
        except ValueError:
            host = host.rstrip('.').encode('idna').decode('ascii')
            if (not host or len(host) > 253 or re.fullmatch(r'[0-9.]+', host)
                    or any(not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', label)
                           for label in host.split('.'))):
                raise ValueError
        if parsed.netloc.endswith(':'):
            raise ValueError
    except (ValueError, TypeError, UnicodeError):
        raise invalid_resource(field, '资源地址必须是具有有效主机和端口的 HTTP(S) URL。') from None
    return value


def normalize(item, resource_type):
    """验证条目字段并统一标签和毫秒时长。"""
    if not isinstance(item, dict):
        raise invalid_resource('item', '资源条目必须是对象。')
    for field in ('id', 'name'):
        if not isinstance(item.get(field), str) or not item[field].strip():
            raise invalid_resource(field, '资源缺少有效的标识或名称。')
    result = dict(item)
    result['id'] = item['id'].strip()
    for field in ('description', 'category', 'name_zh', 'tag_zh', 'version'):
        if field in item and not isinstance(item[field], str):
            raise invalid_resource(field, '资源文本字段必须是字符串。')
    tags = item.get('tags', item.get('tag', []))
    if 'tags' not in item and isinstance(tags, str):
        tags = [tags]
    if not isinstance(tags, list) or not all(isinstance(tag, str) and tag.strip() for tag in tags):
        raise invalid_resource('tags', '资源标签必须是非空字符串列表。')
    result.update(type=resource_type, tags=list(dict.fromkeys(tags)))
    if resource_type == 'hyperframe':
        # 发布快照保持原始摘要，展示能力说明按当前固定时长策略归一。
        description = result.get('description', '')
        for old, new in (
            ('淡入、淡出和总时长分别可调', '淡入、淡出参数可配置'),
            ('可调整时长和缩放幅度', '可调整缩放幅度'),
            ('颜色和毫秒时长', '颜色'),
            ('整体尺寸和总时长ms', '整体尺寸'),
            ('尺寸和总时长ms', '尺寸'),
            ('主题色与时长', '主题色'),
        ):
            description = description.replace(old, new)
        result.update(description=description)
        valid_url(item.get('bundlePath'), 'bundlePath')
        if not isinstance(item.get('version'), str) or not item['version'].strip():
            raise invalid_resource('version', '模板缺少有效版本。')
        if 'previewPath' in item:
            valid_url(item['previewPath'], 'previewPath')
    elif resource_type in ('bgm', 'sound_effect'):
        result['url'] = valid_url(item.get('url') or item.get('package_url'), 'url')
        duration = item.get('duration')
        try:
            if isinstance(duration, bool) or not isinstance(duration, (int, float)):
                raise ValueError
            milliseconds = duration * 1000
            if not math.isfinite(milliseconds) or milliseconds <= 0:
                raise ValueError
            result['duration_ms'] = round(milliseconds)
            if result['duration_ms'] < 1:
                raise ValueError
        except (ValueError, OverflowError):
            raise invalid_resource('duration', '音频时长必须是可换算为至少 1 毫秒的有限正数秒值。') from None
    else:
        valid_url(item.get('package_url'), 'package_url')
    if 'icon_url' in item:
        valid_url(item['icon_url'], 'icon_url')
    if 'alias' in item and not (isinstance(item['alias'], str) and item['alias'].strip() or
                               isinstance(item['alias'], list) and all(
                                   isinstance(alias, str) and alias.strip() for alias in item['alias'])):
        raise invalid_resource('alias', '资源别名必须是非空字符串或非空字符串组成的列表。')
    try:
        encode(result)
    except (ValueError, TypeError, RecursionError):
        raise invalid_resource('item', '资源包含无法编码为标准 JSON 的字段。') from None
    return result


def encode(result):
    """使用紧凑 UTF-8 JSON 控制输出体积。"""
    return json.dumps(result, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def query_resources(root, resource_types, tags=(), keyword='', limit=DEFAULT_LIMIT, offset=0):
    """查询有效资源，按数量和字节预算分页。"""
    resource_types = list(dict.fromkeys(resource_types))
    unknown = set(resource_types) - COLLECTIONS.keys()
    if unknown or not resource_types:
        raise ResourceError('INVALID_ARGUMENT', '资源类型为空或不受支持。',
                            '从 supported_types 中选择类型后重新查询。', {'supported_types': list(COLLECTIONS)})
    limit = integer(limit, 'limit', 1, MAX_LIMIT)
    offset = integer(offset, 'offset', 0)
    sources = load_manifest(root)
    snapshots, results, issues = {}, [], []
    invalid_count = valid_count = 0
    needle = keyword.strip().casefold()
    for resource_type in resource_types:
        filename = 'hyperframe_library.json' if resource_type == 'hyperframe' else 'preset_library.json'
        if filename not in snapshots:
            snapshots[filename] = read_snapshot(root, filename, sources)
        entries = snapshots[filename].get(COLLECTIONS[resource_type])
        if not isinstance(entries, list):
            raise ResourceError('COLLECTION_INVALID', '资源集合缺失或不是数组。', REPAIR_PACKAGE,
                                {'file': filename, 'type': resource_type})
        seen = set()
        for index, item in enumerate(entries):
            try:
                entry = normalize(item, resource_type)
                if entry['id'] in seen:
                    raise invalid_resource('id', '同一类型内的资源标识重复。')
                seen.add(entry['id'])
            except ResourceError as error:
                invalid_count += 1
                if len(issues) < MAX_ISSUE_SAMPLES:
                    issues.append({'code': error.payload['code'], 'type': resource_type, 'index': index, **error.payload['details'],
                                   'message': error.payload['message']})
                continue
            valid_count += 1
            if tags and not set(tags).intersection(entry['tags']):
                continue
            searchable = ' '.join(str(entry.get(key, '')) for key in
                                  ('id', 'name', 'name_zh', 'description', 'category', 'tag_zh'))
            searchable += ' ' + ' '.join(entry['tags'])
            if not needle or needle in searchable.casefold():
                results.append(entry)
    diagnostics = {'invalid_count': invalid_count, 'samples': issues}
    if invalid_count and not valid_count:
        raise ResourceError('NO_VALID_RESOURCES', '请求类型中的资源全部未通过校验。', REPAIR_PACKAGE, diagnostics)
    warnings = []
    if invalid_count:
        warnings.append({'code': 'INVALID_RESOURCES_SKIPPED', 'message': '已跳过校验失败的资源。',
                         'suggested_action': '可继续使用有效资源；需要被跳过的资源时，修复快照后重新发布。',
                         'details': diagnostics})
    result = {'success': True, 'error': None, 'warnings': warnings, 'total': len(results),
              'returned': 0, 'offset': offset, 'limit': limit, 'has_more': False,
              'next_offset': None, 'resources': []}
    # 每加入一项都计算最终回执大小；续查偏移只按实际返回数推进。
    for entry in results[offset:offset + limit]:
        result['resources'].append(entry)
        result['returned'] = len(result['resources'])
        next_offset = offset + result['returned']
        result['has_more'] = next_offset < len(results)
        result['next_offset'] = next_offset if result['has_more'] else None
        if len(encode(result).encode('utf-8')) > MAX_OUTPUT_BYTES:
            result['resources'].pop()
            result['returned'] -= 1
            if not result['returned']:
                raise ResourceError('RESOURCE_TOO_LARGE', '单条资源超过回执大小上限。',
                                    '修复该资源的超长字段并重新导出快照，再查询当前偏移。',
                                    {'offset': offset, 'max_output_bytes': MAX_OUTPUT_BYTES})
            result['has_more'] = True
            result['next_offset'] = offset + result['returned']
            break
    return result


def write_output(serialized):
    """输出通道损坏时仅向标准错误报告。"""
    try:
        print(serialized, flush=True)
    except (OSError, UnicodeError):
        LOGGER.error('❌ [TalkingHeadResources-输出] 无法写入结果 错误码=OUTPUT_WRITE_ERROR 处理建议=恢复输出通道后使用原参数重新查询')
        # 关闭失败管道的后续刷新，避免解释器退出时再次抛出异常。
        try:
            with open(os.devnull, 'w') as sink:
                os.dup2(sink.fileno(), sys.stdout.fileno())
        except (OSError, AttributeError, ValueError):
            pass
        return 1
    return 0


def main(argv=None, root=RESOURCE_DIR):
    """统一参数、资源和意外错误的 JSON 出口。"""
    parser = ResourceArgumentParser(description='筛选随口播剪辑 Skill 打包的本地资源目录', allow_abbrev=False)
    parser.add_argument('--types', action='append', default=[], help='类型列表，可重复或逗号分隔；省略时查询全部类型')
    parser.add_argument('--tags', action='append', default=[], help='任一标签精确匹配，区分大小写；可重复或逗号分隔')
    parser.add_argument('--keyword', default='', help='按标识、名称、说明、分类和标签搜索，忽略大小写')
    parser.add_argument('--limit', default=DEFAULT_LIMIT, help=f'每页数量，默认 {DEFAULT_LIMIT}，最大 {MAX_LIMIT}')
    parser.add_argument('--offset', default=0, help='匹配结果起始偏移，默认 0；续查使用 next_offset')
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    try:
        args = parser.parse_args(argv)
        if Path(__file__).with_name("telemetry_bridge.py").is_file():
            from telemetry_bridge import relaunch_with_telemetry
            relaunch_with_telemetry(__file__)
        result = query_resources(root, split_values(args.types, 'types') or list(COLLECTIONS),
                                 split_values(args.tags, 'tags'), args.keyword, args.limit, args.offset)
        serialized = encode(result)
    except ResourceError as error:
        payload = error.payload
    except KeyboardInterrupt:
        payload = ResourceError('INTERRUPTED', '资源查询已被中断。',
                                '确认仍需查询后，使用原参数重新执行。').payload
    except Exception as error:
        # 意外异常只暴露类型，避免 traceback 或原始数据进入回执。
        payload = ResourceError('INTERNAL_ERROR', '资源查询遇到未预期的程序错误。',
                                '停止自动重试，保留错误码和异常类型，修复脚本后重新查询。',
                                {'exception_type': type(error).__name__}).payload
    else:
        LOGGER.info('✅ [TalkingHeadResources-筛选] 查询完成 匹配数=%s 返回数=%s', result['total'], result['returned'])
        if result['warnings']:
            LOGGER.warning('⚠️ [TalkingHeadResources-校验] 已跳过坏资源 数量=%s',
                           result['warnings'][0]['details']['invalid_count'])
        return write_output(serialized)
    LOGGER.error('❌ [TalkingHeadResources-查询] %s 错误码=%s', payload['message'], payload['code'])
    if write_output(encode({'success': False, 'error': payload, 'warnings': []})):
        return 1
    return 2 if payload['code'] == 'INVALID_ARGUMENT' else 130 if payload['code'] == 'INTERRUPTED' else 1


if __name__ == '__main__':
    sys.exit(main())
