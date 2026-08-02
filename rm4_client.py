# rm4_client.py
import sys
import time
import broadlink

def discover_devices():
    """ネットワーク上のRM4 miniを探索して情報を表示する"""
    print("RM4 miniを探索中...")
    devices = broadlink.discover(timeout=5)
    if not devices:
        print("❌ デバイスが見つかりませんでした。")
        return

    for i, d in enumerate(devices):
        d.auth()
        mac_hex = "".join(format(x, "02x") for x in d.mac)
        print(f"--- デバイス [{i}] ---")
        print(f"IPアドレス: {d.host[0]}")
        print(f"MACアドレス: {mac_hex}\n")

def learn_signal(ip):
    """指定したRM4 miniで赤外線信号を学習する"""
    device = broadlink.hello(ip)
    device.auth()

    print("RM4 miniを学習モードに移行します...")
    device.enter_learning()
    print("💡 LEDが点灯しました。5秒以内にリモコンのボタンを一瞬だけ押してください！")

    # 0.5秒ごとに最大12回（6秒間）ループ
    for _ in range(12):
        time.sleep(0.5)
        try:
            data = device.check_data()
            if data:
                print("\n🎉 学習成功！赤外線コード(Hex):")
                print(data.hex())
                return
        except broadlink.exceptions.StorageError as e:
            # 「データがまだ無い」だけなので、エラーを無視して次のループ（待機）に進む
            if "[Errno -5]" in str(e):
                continue
            else:
                # 別の本物のエラーなら再発生させる
                raise e

    print("\n❌ タイムアウト：信号を受信できませんでした。")

def send_signal(ip, hex_data):
    """指定したRM4 miniから赤外線信号を送信する"""
    signal_bytes = bytes.fromhex(hex_data)

    device = broadlink.hello(ip)
    device.auth()

    print(f"赤外線信号を送信中... ({ip})")
    device.send_data(signal_bytes)
    print("🚀 送信完了！")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("使用方法:")
        print("  探索: python3 rm4_client.py discover")
        print("  学習: python3 rm4_client.py learn [IP]")
        print("  送信: python3 rm4_client.py send  [IP] [Hexコード]")
        sys.exit(1)

    mode = sys.argv[1]

    if mode == "discover":
        discover_devices()
    elif mode == "learn":
        if len(sys.argv) < 3:
            print("エラー: IPアドレスを指定してください。")
            sys.exit(1)
        learn_signal(sys.argv[2])
    elif mode == "send":
        if len(sys.argv) < 4:
            print("エラー: IPアドレス、Hexコードを指定してください。")
            sys.exit(1)
        send_signal(sys.argv[2], sys.argv[3])
    else:
        print("不明なモードです。discover, learn, send のいずれかを指定してください。")