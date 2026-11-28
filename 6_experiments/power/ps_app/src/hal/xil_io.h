#ifndef XIL_IO_H
#define XIL_IO_H
#include "xil_types.h"
static inline u32 Xil_In32(UINTPTR addr) { return *(volatile u32 *)addr; }
static inline void Xil_Out32(UINTPTR addr, u32 val) { *(volatile u32 *)addr = val; }
static inline u16 Xil_In16(UINTPTR addr) { return *(volatile u16 *)addr; }
static inline void Xil_Out16(UINTPTR addr, u16 val) { *(volatile u16 *)addr = val; }
static inline u8 Xil_In8(UINTPTR addr) { return *(volatile u8 *)addr; }
static inline void Xil_Out8(UINTPTR addr, u8 val) { *(volatile u8 *)addr = val; }
#endif
