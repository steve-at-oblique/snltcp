"""Audit the supplied failing 0.1.0 binary with a real 68000 instruction engine.

Requires tools/requirements-audit.txt. OS traps and serial hardware are simulated;
RESET/HELLO bytes are dispatched to the real Python host. This is not a QIMSI
system emulator and does not establish hardware safety or reproduce interrupts.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import hashlib
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host.dispatcher import Dispatcher
from host.wire import Decoder,encode
from unicorn import *
from unicorn.m68k_const import *
import argparse
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('binary', nargs='?', default=str(ROOT / 'bin/snltcp'))
parser.add_argument('--base', type=lambda value: int(value, 0), default=0x100000)
args=parser.parse_args()
binary=Path(args.binary).read_bytes()
expected='c69beb712b16d594bfc4a1d9691c26bb88c47ad70d752ae05a01dd91022cd972'
if hashlib.sha256(binary).hexdigest()!=expected:
 parser.error('this audit targets the exact supplied 0.1.0 binary; hash differs')
if not 0x100000 <= args.base <= 0x200000 or args.base % 2:
 parser.error('--base must be even and between 0x100000 and 0x200000')
base=args.base;stop=0xa0000;stack=0x90000;sysvars=0x28000;table=0x32000;cdb=0x34000;serdrv=0x35000
u=Uc(UC_ARCH_M68K,UC_MODE_BIG_ENDIAN);u.ctl_set_cpu_model(UC_CPU_M68K_M68000);u.mem_map(0,0x400000)
u.mem_write(base,binary)
u.reg_write(UC_M68K_REG_SR,0x2000)
R=lambda n:u.reg_read(globals()['UC_M68K_REG_'+n.upper()])
W=lambda n,v:u.reg_write(globals()['UC_M68K_REG_'+n.upper()],v&0xffffffff)
def m32(a):return int.from_bytes(u.mem_read(a,4),'big')
def s32(a,v):u.mem_write(a,v.to_bytes(4,'big'))
s32(sysvars,int.from_bytes(b'SMSQ','big'));u.mem_write(sysvars+0xa7,b'\x15');s32(sysvars+0x78,table);s32(table+12,cdb);s32(cdb+4,serdrv);s32(serdrv+4,0x36000);u.mem_write(0xd0,b'\x60\x00')
queue=bytearray();calls=[];seconds=0;banner=[];exceptions=[]
with TemporaryDirectory() as directory:
 backend=Dispatcher({'1':directory})
 def interrupt(uc,n,data):
  global seconds
  pc=R('pc');opcode=bytes(u.mem_read(pc,2)).hex();op=R('d0');calls.append((n,op))
  if n==33:
   if op==0:W('a0',sysvars)
   elif op==19:W('d1',seconds//100);seconds+=1
   elif op in (32,34):
    slot=sysvars+(0x44 if op==32 else 0x48);s32(R('a0'),m32(slot));s32(slot,R('a0'))
   else:raise RuntimeError(('trap1',op,hex(pc)))
  elif n==34:
   if op==1:
    assert R('d1')==0;W('a0',655363)
   elif op==2:pass
   else:raise RuntimeError(('trap2',op))
  elif n==35:
   if op==7:
    raw=bytes(u.mem_read(R('a1'),R('d2')&65535));frames=Decoder().feed(raw);assert len(frames)==1,raw
    queue.extend(encode(backend.dispatch(frames[0])));W('d1',len(raw))
   elif op==1:
    if queue:W('d1',queue.pop(0))
    else:W('d0',-1);W('pc',pc+2);return
   else:raise RuntimeError(('trap3',op))
  else:
   exceptions.append((n,hex(pc),opcode));u.emu_stop();return
  W('d0',0);W('pc',pc+2)
 def code(uc,pc,size,data):
  if pc==0x6000:
   a=R('a1');length=int.from_bytes(u.mem_read(a,2),'big');banner.append(bytes(u.mem_read(a+2,length)).decode());sp=R('a7');W('pc',m32(sp));W('a7',sp+4);W('d0',0)
 u.hook_add(UC_HOOK_INTR,interrupt);u.hook_add(UC_HOOK_CODE,code)
 def run(entry):
  W('a7',stack);s32(stack,stop);u.emu_start(entry,stop,count=50000)
  assert R('pc')==stop and not exceptions, ('did not return cleanly',exceptions)
  print('run',hex(entry),'PC',hex(R('pc')),'D0',hex(R('d0')),'state',bytes(u.mem_read(base+8,32)).hex(),'exceptions',exceptions,flush=True)
 run(base)
 assert R('d0')==0 and bytes(u.mem_read(base+20,1))==b'\x0f'
 print('banner',banner,'lists',hex(m32(sysvars+0x48)),hex(m32(sysvars+0x44)),flush=True)
 for name,link in [(b'SNL1_probe',m32(sysvars+0x48)),(b'TCP_localhost:80',m32(sysvars+0x44))]:
  W('a0',0x80000);u.mem_write(0x80000,len(name).to_bytes(2,'big')+name);W('a1',0x80000);W('a2',table+16);W('a3',link-24);W('a4',m32(link+8));W('a5',link);W('a6',sysvars);W('d7',0x000b0004);before={r:u.reg_read(r) for r in range(UC_M68K_REG_A0,UC_M68K_REG_D7+1) if r not in (UC_M68K_REG_A7,UC_M68K_REG_D0)};run(m32(link+8))
  assert R('d0')==0xffffffed and R('a7')==stack+4
  assert all(u.reg_read(r)==value for r,value in before.items())
  assert bytes(u.mem_read(base+21,1))==b'\x00'
 assert m32(base+32)==1 and m32(base+36)==1
 backend.close()
 print('host requests and traps',len(calls),flush=True)
