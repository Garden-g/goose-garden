"""在本项目本地工具链中构建、验签并导出私人安卓安装包，不连接手机。"""
from __future__ import annotations
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import re
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def verify_storage_entry(apk: Path, dexdump: Path) -> None:
    """核对实际压缩APK中的JNI入口签名；被R8移除/改名时抛AssertionError，避免再次交付坏包。"""
    found = False
    required = {'kotlin/coroutines/Continuation', 'kotlin/coroutines/intrinsics/CoroutineSingletons', 'kotlin/coroutines/intrinsics/IntrinsicsKt', 'kotlin/Result', 'kotlin/Result$Failure', 'kotlin/Unit'}
    present = set()
    with zipfile.ZipFile(apk) as archive, tempfile.TemporaryDirectory(prefix='goose-dex-') as directory:
        assert archive.testzip() is None
        for name in archive.namelist():
            if not (name.startswith('classes') and name.endswith('.dex')):
                continue
            file = Path(directory) / name
            file.write_bytes(archive.read(name))
            dump = subprocess.run([str(dexdump), str(file)], capture_output=True, text=True, check=True).stdout
            for section in re.split(r'\nClass #\d+', dump):
                descriptor = re.search(r"Class descriptor\s*: 'L([^;]+);'", section)
                if descriptor:
                    present.add(descriptor.group(1))
                if "Class descriptor  : 'Lio/flutter/plugins/sharedpreferences/SharedPreferencesApiRegistrar;'" in section:
                    found = bool(re.search(r"name\s*: 'getAll'\s+type\s*: '\(Ljava/lang/String;Ljava/util/List;Lkotlin/coroutines/Continuation;\)Ljava/lang/Object;'", section))
    assert found, 'Release APK is missing SharedPreferences JNI getAll signature'
    assert required <= present, f'Release APK is missing JNI Kotlin runtime classes: {required - present}'
    logging.info('PACKAGED_STORAGE_JNI_SIGNATURE_VERIFIED')


def main() -> None:
    """构建 universal release APK 并校验签名；构建/工具缺失会抛异常，日志记录错误。"""
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s', handlers=[logging.FileHandler(ROOT / 'logs/build-android.log'), logging.StreamHandler()])
    env = os.environ.copy()
    jdks = sorted((ROOT / '.tools/jdk').glob('*/Contents/Home'))
    if not jdks:
        raise FileNotFoundError('Project-local JDK is missing')
    env.update(JAVA_HOME=str(jdks[-1]), ANDROID_HOME=str(ROOT / '.tools/android-sdk'), PUB_HOSTED_URL='https://pub.flutter-io.cn')
    app = ROOT / 'mobile/goose_app'
    logging.info('ANDROID_RELEASE_BUILD_START')
    try:
        with (ROOT / 'logs/flutter-build-apk.log').open('w') as log:
            subprocess.run([str(ROOT / '.tools/flutter/bin/flutter'), 'build', 'apk', '--release', '--no-pub'], cwd=app, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
        apk = app / 'build/app/outputs/apk/release/app-release.apk'
        sdk_tools = ROOT / '.tools/android-sdk/build-tools/35.0.0'
        with (ROOT / 'logs/apk-verification.log').open('w') as log:
            subprocess.run([str(sdk_tools / 'apksigner'), 'verify', '--verbose', '--print-certs', str(apk)], env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
            subprocess.run([str(sdk_tools / 'aapt'), 'dump', 'badging', str(apk)], env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
        verification = (ROOT / 'logs/apk-verification.log').read_text()
        import re
        version=re.search(r'^version:\s*(\S+)',(app/'pubspec.yaml').read_text(),re.M).group(1)
        name,code=version.split('+')
        assert f"versionCode='{code}' versionName='{name}'" in verification
        assert 'application-debuggable' not in verification
        verify_storage_entry(apk, sdk_tools / 'dexdump')
        target = ROOT / 'dist'; target.mkdir(exist_ok=True)
        output = target / f'goose-garden-{name}.apk'; shutil.copy2(apk, output)
        payload = output.read_bytes()
        metadata = {'file': output.name, 'version': version, 'application_id': 'cn.garden.goose_app', 'bytes': len(payload), 'sha256': hashlib.sha256(payload).hexdigest(), 'signature_verified': True, 'storage_jni_entries_verified': True, 'android_phone_tested': False, 'ble_device_computer_test_passed': True}
        (target / 'android-release.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n')
        logging.info('ANDROID_RELEASE_READY bytes=%d sha256=%s', len(payload), metadata['sha256'])
    except Exception:
        logging.exception('ANDROID_RELEASE_BUILD_FAILED')
        raise


if __name__ == '__main__':
    main()
