ENTRY(_start)
MEMORY {
  DDR (rwx) : ORIGIN = 0x00100000, LENGTH = 0x00800000
}
SECTIONS {
  .text : { *(.text.start) *(.text*) *(.text.*) } > DDR
  .rodata : { *(.rodata*) *(.rodata.*) } > DDR
  .data : { *(.data*) *(.data.*) } > DDR
  .bss (NOLOAD) : {
    __bss_start = .;
    *(.bss*) *(.bss.*) *(COMMON)
    __bss_end = .;
  } > DDR
  _stack_top = ORIGIN(DDR) + LENGTH(DDR);
}
