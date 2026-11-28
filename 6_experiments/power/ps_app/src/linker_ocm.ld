ENTRY(_start)
MEMORY {
  OCM (rwx) : ORIGIN = 0xFFFC0000, LENGTH = 0x0003F000
}
SECTIONS {
  .text : { *(.text.start) *(.text*) *(.text.*) } > OCM
  .rodata : { *(.rodata*) *(.rodata.*) } > OCM
  .data : { *(.data*) *(.data.*) } > OCM
  .bss (NOLOAD) : {
    __bss_start = .;
    *(.bss*) *(.bss.*) *(COMMON)
    __bss_end = .;
  } > OCM
  _stack_top = ORIGIN(OCM) + LENGTH(OCM);
}
