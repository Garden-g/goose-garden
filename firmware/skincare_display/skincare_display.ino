// 首个显示版本：只显示用户提供的护肤示例，不代表今天应使用的正式周计划。
// 屏幕驱动沿用该型号官方 U8g2 示例，未修改屏幕初始化电压/时序。
#include "ST7305_U8g2.h"
#include "skincare_bitmap.h"

// 与微雪 ESP32-S3-RLCD-4.2 原理图和示例逐一核对的 SPI 引脚。
static ST7305_U8g2 lcd(11, 12, 5, 40, 41);

/**
 * 初始化显示并输出固定护肤卡片。
 * 参数：无。返回值：无。异常：Arduino 不使用 C++ 异常；初始化失败时需查串口日志。
 */
void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.println("[INFO] skincare_display: initializing official ST7305 driver");
  lcd.begin(0, U8G2_R1);  // 横屏 400×300，与用户当前出厂界面方向一致。
  U8G2 *screen = lcd.getU8g2();
  screen->clearBuffer();
  screen->setDrawColor(1);
  screen->drawXBMP(0, 0, 400, 300, skincare_bitmap);
  // 实物照片确认此面板在官方初始化下的像素极性与预览相反。
  // 只翻转帧缓冲中的黑白位，让实物显示为浅底黑字，保留官方电压和时序。
  uint8_t *buffer = screen->getBufferPtr();
  const size_t bytes = static_cast<size_t>(screen->getBufferTileWidth()) *
                       screen->getBufferTileHeight() * 8;
  for (size_t i = 0; i < bytes; ++i) {
    buffer[i] ^= 0xFF;
  }
  screen->sendBuffer();
  Serial.println("[INFO] skincare_display: FRAME_SENT; theme=light; example=Eucerin/retinol/PM");
}

/**
 * 保持静态显示，不重复刷新或开启无线功能。
 * 参数：无。返回值：无。异常：无；周期性日志便于确认设备没有重启。
 */
void loop() {
  delay(10000);
  Serial.println("[INFO] skincare_display: alive");
}
