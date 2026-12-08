// Generic register-map I2C target for Renode (sensors without a built-in Renode model).
// Usage in .resc:
//   include @models/GenericRegisterI2C.cs
//   machine LoadPlatformDescriptionFromString "bmp581: I2C.GenericRegisterI2C @ i2c1 0x46"
//   machine LoadPlatformDescriptionFromString "tmp117: I2C.GenericRegisterI2C @ i2c1 0x48 { registerWidth: 2; autoIncrement: false }"
//   sysbus.i2c1.bmp581 SetRegister 0x01 0x50          # e.g. CHIP_ID from the datasheet
//   sysbus.i2c1.bmp581 SetRegisters 0x1D "00 00 19"   # consecutive 8-bit registers
//   sysbus.i2c1.tmp117 SetRegister 0x00 0x0C80        # 16-bit register (registerWidth: 2) = 25.00 C
//   sysbus.i2c1.tmp117 SetSequence 0x00 "0C80 0C90 0CA0"   # value changes each time the firmware reads it
//   sysbus.i2c1.bmp581 SetSequence 0x1D "000019 008019"    # multi-byte value, LSB in the lowest register
// Protocol (most sensors): first written byte = register pointer; further written bytes are stored;
// reads return from the pointer. registerWidth 2 = 16-bit registers sent MSB first (TI style).
using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.I2C
{
    public class GenericRegisterI2C : II2CPeripheral
    {
        public GenericRegisterI2C(int registerCount = 256, bool autoIncrement = true, int registerWidth = 1)
        {
            width = registerWidth == 2 ? 2 : 1;
            regs = new int[registerCount];
            defaults = new int[registerCount];
            this.autoIncrement = autoIncrement;
        }

        public void SetRegister(int address, int value)
        {
            var mask = width == 2 ? 0xFFFF : 0xFF;
            regs[address % regs.Length] = value & mask;
            defaults[address % regs.Length] = value & mask;
        }

        public void SetRegisters(int start, string hexValues)
        {
            var vals = Tokens(hexValues).Select(t => Convert.ToInt32(t, 16)).ToArray();
            for(var i = 0; i < vals.Length; i++) SetRegister(start + i, vals[i]);
        }

        public int GetRegister(int address) => regs[address % regs.Length];

        // A list of values that replaces the register value each time a read starts at `start`.
        // For 8-bit registers a token can span several registers (LSB in the lowest register).
        public void SetSequence(int start, string hexValues)
        {
            sequences[start % regs.Length] = Tokens(hexValues).ToList();
            seqIndex[start % regs.Length] = 0;
            ApplySequence(start % regs.Length);
        }

        public void ClearSequence(int start) { sequences.Remove(start % regs.Length); }

        public void Write(byte[] data)
        {
            if(data.Length == 0) return;
            pointer = data[0] % regs.Length;
            readStarted = false;
            var payload = data.Skip(1).ToArray();
            this.Log(LogLevel.Debug, "pointer=0x{0:X2} write {1}", pointer, BitConverter.ToString(payload));
            if(width == 1)
            {
                foreach(var b in payload) { regs[pointer] = b; Advance(); }
            }
            else
            {
                for(var i = 0; i + 1 < payload.Length; i += 2) { regs[pointer] = payload[i] << 8 | payload[i + 1]; Advance(); }
            }
        }

        public byte[] Read(int count = 1)
        {
            if(!readStarted)
            {
                readStarted = true;
                if(sequences.ContainsKey(pointer)) { seqIndex[pointer] = (seqIndex[pointer] + 1) % sequences[pointer].Count; ApplySequence(pointer); }
            }
            var result = new byte[count];
            var start = pointer;
            for(var i = 0; i < count; i++)
            {
                if(width == 1) { result[i] = (byte)regs[pointer]; Advance(); }
                else
                {
                    result[i] = (byte)(halfRead ? regs[pointer] & 0xFF : regs[pointer] >> 8);
                    halfRead = !halfRead;
                    if(!halfRead) Advance();
                }
            }
            this.Log(LogLevel.Debug, "read {0} from 0x{1:X2}", BitConverter.ToString(result), start);
            return result;
        }

        public void FinishTransmission() { halfRead = false; readStarted = false; }

        public void Reset()
        {
            Array.Copy(defaults, regs, regs.Length);
            pointer = 0; halfRead = false; readStarted = false;
            foreach(var k in seqIndex.Keys.ToList()) { seqIndex[k] = 0; ApplySequence(k); }
        }

        private void ApplySequence(int start)
        {
            var token = sequences[start][seqIndex[start]];
            var value = Convert.ToInt64(token, 16);
            if(width == 2) { regs[start] = (int)(value & 0xFFFF); return; }
            var nbytes = Math.Max(1, (token.Length + 1) / 2);
            for(var i = 0; i < nbytes; i++) regs[(start + i) % regs.Length] = (int)((value >> (8 * i)) & 0xFF);
        }

        private static IEnumerable<string> Tokens(string s) =>
            s.Split(new[]{' ', ',', ';'}, StringSplitOptions.RemoveEmptyEntries).Select(t => t.Replace("0x", "").Replace("0X", ""));

        private void Advance() { if(autoIncrement) pointer = (pointer + 1) % regs.Length; }

        private readonly int width;
        private readonly int[] regs;
        private readonly int[] defaults;
        private readonly bool autoIncrement;
        private readonly Dictionary<int, List<string>> sequences = new Dictionary<int, List<string>>();
        private readonly Dictionary<int, int> seqIndex = new Dictionary<int, int>();
        private int pointer;
        private bool halfRead;
        private bool readStarted;
    }
}
