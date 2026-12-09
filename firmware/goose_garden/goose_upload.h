#pragma once
#include <stddef.h>
#include <stdint.h>

/** 小型分时上传调度器：不持有音频、不访问串口，每轮最多推进一个包。 */
struct GooseUpload {
  enum Stage { Idle, Header, Data, End } stage=Idle;
  size_t total=0, offset=0;
  uint32_t started=0, progressed=0;
  static constexpr uint32_t kTotalTimeout=20000, kStallTimeout=1500;

  /** 开始size字节上传；now是毫秒，返回是否合法；正在传输/空数据不覆盖状态，无异常。 */
  bool begin(size_t size, uint32_t now) {
    if(stage!=Idle || !size || size>224000 || size%2)return false;
    total=size;offset=0;started=progressed=now;stage=Header;return true;
  }
  /** 判断心跳丢失、整段超时或无进展；now为毫秒，host为主机活跃状态，返回是否须取消，无异常。 */
  bool expired(uint32_t now, bool host) const {
    return stage!=Idle && (!host || uint32_t(now-started)>=kTotalTimeout || uint32_t(now-progressed)>=kStallTimeout);
  }
  /** 计算下一个原始音频包的字节数；无参数，返回0..120，每包base64后可放入默认小USB缓冲。 */
  size_t chunk() const {return stage==Data?(total-offset<120?total-offset:120):0;}
  /** 一行已完整写入后推进状态；now为毫秒，无返回值，无异常，不在空间不足时调用。 */
  void advance(uint32_t now) {
    progressed=now;
    if(stage==Header)stage=Data;
    else if(stage==Data){offset+=chunk();if(offset==total)stage=End;}
    else if(stage==End)cancel();
  }
  /** 取消并清空传输游标；无参数/返回值，无异常，调用者负责归还音频缓冲所有权。 */
  void cancel(){stage=Idle;total=offset=0;}
};
