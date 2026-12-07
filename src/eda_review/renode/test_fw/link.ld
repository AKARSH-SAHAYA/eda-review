MEMORY { FLASH (rx) : ORIGIN = 0x08000000, LENGTH = 2048K  RAM (rwx) : ORIGIN = 0x20000000, LENGTH = 128K }
SECTIONS { .text : { KEEP(*(.isr_vector)) *(.text*) *(.rodata*) } > FLASH  .bss : { *(.bss*) *(COMMON) } > RAM }
