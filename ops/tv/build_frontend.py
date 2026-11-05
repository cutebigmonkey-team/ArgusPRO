"""Build against the workspace's existing Emscripten SDK, without network access."""
from pathlib import Path
import os,subprocess
repo=Path(__file__).resolve().parents[2]
sdk=repo.parent/'.analytics-tools/emsdk'
env=os.environ.copy();env['EM_CONFIG']=str(sdk/'.emscripten')
env['PATH']=str(sdk/'python/3.13.3_64bit')+os.pathsep+env['PATH']
env['EMSDK_PYTHON']=str(sdk/'python/3.13.3_64bit/python.exe')
sources=sorted((repo/'frontend/src').rglob('*.cpp'))
args=[env['EMSDK_PYTHON'],str(sdk/'upstream/emscripten/em++.py'),*map(str,sources),'-std=c++20','-O3','-flto','-DARGUS_CLOUD_APP=1',
 '-I'+str(repo/'frontend/src'),'-I'+str(repo/'frontend/src/third_party'),'--bind','-sMODULARIZE=1','-sEXPORT_NAME=ArgusModule','-sENVIRONMENT=web',
 '-sALLOW_MEMORY_GROWTH=1','-sFETCH=1','-sEXPORTED_RUNTIME_METHODS=["ccall","cwrap"]','-sNO_EXIT_RUNTIME=1','-sMALLOC=emmalloc','-sFILESYSTEM=0','-sDYNAMIC_EXECUTION=0','-o',str(repo/'frontend/web/app.js')]
print('Compiling',len(sources),'C++ files',flush=True)
subprocess.run(args,env=env,check=True)
