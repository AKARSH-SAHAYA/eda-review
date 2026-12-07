/* Bare-metal STM32H743 self-test for the eda-review Renode setup:
   prints over USART1, reads register 0x01 of an I2C device at 0x46 via I2C1. */
#include <stdint.h>
#define REG(a) (*(volatile uint32_t *)(a))
#define USART1 0x40011000u
#define I2C1   0x40005400u
static void putc_(char c){ while(!(REG(USART1+0x1C)&(1u<<7))); REG(USART1+0x28)=(uint8_t)c; }
static void puts_(const char*s){ while(*s) putc_(*s++); }
static void hex8(uint8_t v){ const char*h="0123456789ABCDEF"; putc_(h[v>>4]); putc_(h[v&15]); }
static int wait(uint32_t mask){ for(uint32_t i=0;i<1000000;i++) if(REG(I2C1+0x18)&mask) return 0; return -1; }
static int i2c_read_reg(uint8_t addr, uint8_t reg, uint8_t *out){
  REG(I2C1+0x04) = (addr<<1) | (1u<<16) | (1u<<13);                 /* write 1 byte, START */
  if(wait(1u<<1)) return -1; REG(I2C1+0x28) = reg;                   /* TXIS -> TXDR */
  if(wait(1u<<6)) return -2;                                         /* TC */
  REG(I2C1+0x04) = (addr<<1) | (1u<<10) | (1u<<16) | (1u<<25) | (1u<<13); /* read 1, AUTOEND, START */
  if(wait(1u<<2)) return -3; *out = (uint8_t)REG(I2C1+0x24);         /* RXNE -> RXDR */
  if(wait(1u<<5)) return -4; REG(I2C1+0x1C) = (1u<<5);               /* STOPF clear */
  return 0;
}
void reset_handler(void){
  REG(USART1+0x0C) = 0x45;                     /* BRR (ignored by sim) */
  REG(USART1+0x00) = (1u<<0)|(1u<<3);          /* UE | TE */
  puts_("EDA-REVIEW SELFTEST: boot ok\r\n");
  REG(I2C1+0x00) = 1;                          /* PE */
  uint8_t id=0; int r = i2c_read_reg(0x46, 0x01, &id);
  if(r){ puts_("I2C error "); putc_('0'-r); puts_("\r\n"); }
  else { puts_("I2C 0x46 reg 0x01 = 0x"); hex8(id); puts_("\r\n"); }
  puts_("SELFTEST DONE\r\n");
  for(;;);
}
__attribute__((section(".isr_vector"))) const uint32_t vectors[2] = { 0x20020000u, (uint32_t)reset_handler };
