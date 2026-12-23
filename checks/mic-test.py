"""Сравнение входов ALSA по уровню сигнала без записи аудиофайлов."""
import audioop
import statistics
from pathlib import Path
import subprocess
from concurrent.futures import ThreadPoolExecutor
from time import sleep

def measure(card: str) -> str:
    """
    Вход: card (str) — имя карты ALSA.
    Выход: str — уровни сигнала или ошибка захвата.
    Измеряет RMS блоками по 20 мс на частоте захвата VoiceDialog.
    """
    try:
        result = subprocess.run(['arecord', '-q', '-D', f'plughw:CARD={card},DEV=0',
                                 '-t', 'raw', '-f', 'S16_LE', '-c', '1', '-r', '48000',
                                 '-d', '8'], capture_output=True, timeout=11)
    except subprocess.TimeoutExpired:
        return f'{card}: нет данных за 11 секунд'
    if result.returncode or len(result.stdout) < 768000:
        return f'{card}: ошибка захвата {result.stderr.decode(errors="replace")}'
    rms = [audioop.rms(result.stdout[i:i+1920], 2) for i in range(0, 768000, 1920)]
    noise = statistics.median(rms[10:90])
    speech = sorted(rms[150:])[int(250 * .95)]
    return f'{card:14} фон={noise:6.0f}  речь (95%)={speech:6}  пик={max(rms[150:]):6}'

if __name__ == '__main__':
    cards = [path.read_text().strip() for path in Path("/proc/asound").glob("card*/id")
             if list(path.parent.glob("pcm*c"))]
    if not cards:
        raise SystemExit("Нет входов ALSA")
    with ThreadPoolExecutor(len(cards)) as pool:
        print('Тишина 3 секунды…', flush=True)
        jobs = [pool.submit(measure, card) for card in cards]
        sleep(3)
        print('Говори 5 секунд: Кекс, проверка микрофона, раз, два, три…', flush=True)
        for job in jobs:
            print(job.result())
