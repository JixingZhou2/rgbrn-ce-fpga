/* Minimal AArch64 bare-metal startup for the ZCU102 System Controller app. */
    .section .text.start, "ax"
    .global _start
_start:
    ldr     x0, =_stack_top
    mov     sp, x0
    /* zero .bss */
    ldr     x0, =__bss_start
    ldr     x1, =__bss_end
    mov     x2, #0
1:  cmp     x0, x1
    b.ge    2f
    str     x2, [x0], #8
    b       1b
2:  bl      main
3:  b       3b
