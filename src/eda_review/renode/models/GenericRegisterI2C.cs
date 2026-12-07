// Generic register-map I2C target for Renode.
// Usage in .resc:
//   include @models/GenericRegisterI2C.cs
//   machine LoadPlatformDescriptionFromString "bmp581: I2C.GenericRegisterI2C @ i2c1 0x46"
//   sysbus.i2c1.bmp581 SetRegister 0x01 0x50          # e.g. CHIP_ID from datasheet
//   sysbus.i2c1.bmp581 SetRegisters 0x1D "00 80 3F"   # several consecutive registers
// Protocol (typical of most sensors): first written byte = register pointer,
// further written bytes are stored with auto-increment; reads return from the pointer with auto-increment.
using System;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.I2C
{
    public class GenericRegisterI2C : II2CPeripheral
    {
        public GenericRegisterI2C(int registerCount = 256, bool autoIncrement = true)
        {
            regs = new byte[registerCount];
            defaults = new byte[registerCount];
            this.autoIncrement = autoIncrement;
        }

        public void SetRegister(int address, int value)
        {
            regs[address % regs.Length] = (byte)value;
            defaults[address % regs.Length] = (byte)value;
        }

        public void SetRegisters(int start, string hexBytes)
        {
            var bytes = hexBytes.Split(new[]{' ', ',', ';'}, StringSplitOptions.RemoveEmptyEntries)
                                .Select(b => Convert.ToByte(b.Replace("0x", ""), 16)).ToArray();
            for(var i = 0; i < bytes.Length; i++) SetRegister(start + i, bytes[i]);
        }

        public int GetRegister(int address) => regs[address % regs.Length];

        public void Write(byte[] data)
        {
            if(data.Length == 0) return;
            pointer = data[0] % regs.Length;
            this.Log(LogLevel.Debug, "pointer=0x{0:X2} write {1}", pointer, BitConverter.ToString(data.Skip(1).ToArray()));
            foreach(var b in data.Skip(1)) { regs[pointer] = b; Advance(); }
        }

        public byte[] Read(int count = 1)
        {
            var result = new byte[count];
            for(var i = 0; i < count; i++) { result[i] = regs[pointer]; Advance(); }
            this.Log(LogLevel.Debug, "read {0} from 0x{1:X2}", BitConverter.ToString(result), (pointer - count + regs.Length) % regs.Length);
            return result;
        }

        public void FinishTransmission() { }

        public void Reset()
        {
            Array.Copy(defaults, regs, regs.Length);
            pointer = 0;
        }

        private void Advance() { if(autoIncrement) pointer = (pointer + 1) % regs.Length; }

        private readonly byte[] regs;
        private readonly byte[] defaults;
        private readonly bool autoIncrement;
        private int pointer;
    }
}
