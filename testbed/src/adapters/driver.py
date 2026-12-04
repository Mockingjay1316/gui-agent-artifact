"""Cua Driver service readiness and Controller-owned video lifecycle."""
import json

from src.adapters.docker_ops import execute, get_bytes


def control(desktop, action):
    return json.loads(execute(desktop, ['python3', '/opt/rtc/driver_control.py', action])['stdout'])


def start_recording(desktop, records):
    response = control(desktop, 'start')
    records.json('artifacts/desktop/recording-start.json', response)
    state = response['structuredContent']
    if not state['video_active'] or state.get('last_error'):
        raise RuntimeError(f'Cua Driver could not start video: {state}')
    return state


def finish_recording(desktop, records):
    # Export a recoverable file even if the stop request itself reports an error.
    errors = []
    metadata = {}
    try:
        metadata['stop'] = control(desktop, 'stop')
        state = metadata['stop']['structuredContent']
        if state.get('last_error'):
            errors.append(state['last_error'])
    except Exception as error:
        errors.append(str(error))
    path = '/home/user/rtc-recording/recording.mp4'
    try:
        video = get_bytes(desktop, path)
        metadata['artifact'] = records.file('artifacts/desktop/recording.mp4', video)
        metadata['bytes'] = len(video)
        metadata['media'] = json.loads(execute(desktop, ['ffprobe', '-v', 'error', '-show_format',
            '-show_streams', '-of', 'json', path])['stdout'])
        stream = next(s for s in metadata['media']['streams'] if s['codec_type'] == 'video')
        if (stream['width'], stream['height']) != (1920, 1080) or float(metadata['media']['format']['duration']) <= 0:
            errors.append('Recording has invalid dimensions or duration')
    except Exception as error:
        errors.append(str(error))
    metadata['errors'] = errors
    records.json('artifacts/desktop/recording.json', metadata)
    if errors:
        raise RuntimeError('; '.join(errors))
    return metadata
