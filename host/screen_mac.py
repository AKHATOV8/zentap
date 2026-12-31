"""Захват экрана Mac через ScreenCaptureKit: ~24 к/с против ~5 к/с у mss."""
import subprocess
import threading
import time

import CoreMedia
import libdispatch
import objc
import Quartz
import ScreenCaptureKit as SC
from Foundation import NSObject
from PIL import Image

BGRA = 0x42475241  # kCVPixelFormatType_32BGRA


def _wait(call):
    """Ждёт асинхронный вызов Apple и возвращает аргументы его callback."""
    done, result = threading.Event(), []

    def callback(*args):  # обязан вернуть None, иначе PyObjC роняет процесс
        result.extend(args)
        done.set()

    call(callback)
    if not done.wait(10):
        raise RuntimeError("macOS не ответила на запрос захвата экрана")
    if result[-1] is not None:
        raise RuntimeError(f"Захват экрана недоступен: {result[-1].localizedDescription()}")
    return result


def _read(pixels):
    """Копирует пиксели кадра."""
    Quartz.CVPixelBufferLockBaseAddress(pixels, 1)
    try:
        width, height = Quartz.CVPixelBufferGetWidth(pixels), Quartz.CVPixelBufferGetHeight(pixels)
        stride = Quartz.CVPixelBufferGetBytesPerRow(pixels)
        data = bytes(Quartz.CVPixelBufferGetBaseAddress(pixels).as_buffer(stride * height))
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(pixels, 1)
    return width, height, stride, data


def _sound(sample):
    """Байты звука из буфера Apple: 48 кГц, стерео, float32, сначала весь левый канал, потом весь правый."""
    block = CoreMedia.CMSampleBufferGetDataBuffer(sample)
    status, data = CoreMedia.CMBlockBufferCopyDataBytes(block, 0, CoreMedia.CMBlockBufferGetDataLength(block), None)
    return bytes(data) if status == 0 else None


class _Output(NSObject, protocols=[objc.protocolNamed("SCStreamOutput"), objc.protocolNamed("SCStreamDelegate")]):
    frame = None
    error = None
    on_audio = None

    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, kind):
        try:
            if kind == 1:  # звук
                if self.on_audio and (data := _sound(sample)):
                    self.on_audio(data)
                return
            pixels = CoreMedia.CMSampleBufferGetImageBuffer(sample)  # None — экран не менялся
            if pixels is not None:
                self.frame = pixels  # копируем только в grab(): копия каждого кадра зря занимала бы процессор
        except Exception as error:  # исключение в обработчике Apple роняет весь процесс
            self.error = repr(error)

    def stream_didStopWithError_(self, stream, error):
        self.error = str(error.localizedDescription())


class Screen:
    @staticmethod
    def _display():
        content, _ = _wait(SC.SCShareableContent.getShareableContentWithCompletionHandler_)
        main = Quartz.CGMainDisplayID()
        return next((d for d in content.displays() if d.displayID() == main), None)

    def __init__(self, max_width):
        display = self._display()
        if display is None:
            # Экран спит: будим его, как это сделало бы нажатие клавиши, и пробуем ещё раз
            subprocess.Popen(["caffeinate", "-u", "-t", "5"])
            time.sleep(2)
            display = self._display()
        if display is None:
            # shortcut: заблокированный Mac не показывает экран программам; чтобы входить в спящий компьютер, нужен системный агент входа
            raise RuntimeError("экран выключен или заблокирован")
        self.box = (0, 0, display.width(), display.height())
        self._max_width, self._restarts = max_width, 0
        self._start(display)

    def _start(self, display, heard=None):
        max_width = self._max_width
        native = Quartz.CGDisplayModeGetPixelWidth(Quartz.CGDisplayCopyDisplayMode(Quartz.CGMainDisplayID()))
        width = min(max_width, native)
        config = SC.SCStreamConfiguration.alloc().init()
        config.setWidth_(width)
        config.setHeight_(round(width * display.height() / display.width()))
        config.setPixelFormat_(BGRA)
        config.setQueueDepth_(5)  # один кадр держим мы, остальные нужны системе
        config.setShowsCursor_(False)  # курсор рисует телефон, так он плавнее
        config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 30))
        config.setCapturesAudio_(True)
        config.setSampleRate_(48000)
        config.setChannelCount_(2)
        config.setExcludesCurrentProcessAudio_(True)

        self._output = _Output.alloc().init()
        self._output.on_audio = heard
        everything = SC.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
        self._stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(everything, config, self._output)
        queue = libdispatch.dispatch_queue_create(b"zentap.capture", None)
        ok, error = self._stream.addStreamOutput_type_sampleHandlerQueue_error_(self._output, 0, queue, None)
        if not ok:
            raise RuntimeError(f"Захват экрана недоступен: {error}")
        # Звук идёт той же очередью; если система его не дала, экран всё равно работает
        self._stream.addStreamOutput_type_sampleHandlerQueue_error_(self._output, 1, queue, None)
        _wait(self._stream.startCaptureWithCompletionHandler_)

    @property
    def on_audio(self):
        return self._output.on_audio

    @on_audio.setter
    def on_audio(self, heard):
        """heard(bytes) вызывается из потока захвата для каждого куска звука; None — звук не нужен."""
        self._output.on_audio = heard

    def grab(self):
        """Новый кадр или None, если экран не менялся."""
        if self._output.error:
            # Система иногда сама останавливает захват (смена экрана, нехватка памяти, свой запрос разрешения).
            # Это не повод рвать связь: запускаем захват заново; сдаёмся только после трёх неудач подряд.
            self._restarts += 1
            display = self._display() if self._restarts <= 3 else None
            if display is None:
                raise RuntimeError(f"macOS остановила захват: {self._output.error}")
            time.sleep(0.5)
            self._start(display, self._output.on_audio)
            return None
        frame, self._output.frame = self._output.frame, None
        if frame is not None:
            self._restarts = 0
            width, height, stride, data = _read(frame)
            return Image.frombuffer("RGB", (width, height), data, "raw", "BGRX", stride, 1)

    def close(self):
        self._stream.stopCaptureWithCompletionHandler_(lambda error: None)
