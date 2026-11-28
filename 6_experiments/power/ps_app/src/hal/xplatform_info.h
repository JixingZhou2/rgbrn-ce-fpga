#ifndef XPLATFORM_INFO_H
#define XPLATFORM_INFO_H
#include "xil_types.h"
#define XPLAT_ZYNQ     0x00000001U
#define XPLAT_ZYNQMP   0x00000002U
static inline u32 XGetPlatform_Info(void) { return (u32)XPLAT_ZYNQMP; }
#endif
