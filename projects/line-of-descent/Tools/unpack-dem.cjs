// Decompress the numeric GeoTIFF float cells. No texturing or image operations.
const fs = require('fs'), zlib = require('zlib'), crypto = require('crypto')
const die = message => { throw Error(message) }
for (const name of process.argv.slice(2)) {
  const data = fs.readFileSync(name)
  const u16 = i => data.readUInt16LE(i), u32 = i => data.readUInt32LE(i)
  if (u16(0) !== 0x4949 || u16(2) !== 42) die('Not little endian classic TIFF')
  const p = u32(4), tags = {}
  for (let i=0;i<u16(p);i++) {
    const off = p+2+12*i, type = u16(off+2), length = u32(off+4)
    const size = ({2:1,3:2,4:4,12:8})[type]
    if (!size) continue
    const pos = (length*size <= 4) ? off+8 : u32(off+8)
    tags[u16(off)] = type === 2 ? data.toString('ascii', pos, pos+length-1) :
      Array.from({length}, (_,i) => size === 8 ? data.readDoubleLE(pos+size*i) :
                    size === 4 ? u32(pos+size*i) : u16(pos+size*i))
  }
  const W=tags[256][0], H=tags[257][0], w=tags[322][0], h=tags[323][0]
  for (const [t,v] of [[258,32],[259,8],[277,1],[317,3],[339,3]])
    if (tags[t][0] !== v) die(name + ' unexpected format ' + t)
  if (tags[42113] !== undefined) die(name + ' has NoData ' + tags[42113] + ', handle explicitly')
  const west=Math.round(tags[33922][3]), north=Math.round(tags[33922][4])
  if(Math.abs(west-tags[33922][3])>1e-8 || Math.abs(north-tags[33922][4])>1e-8) die('Unexpected origin')
  if (Math.abs(W*tags[33550][0]-1)>1e-8 || Math.abs(H*tags[33550][1]-1)>1e-8) die('Unknown scale')
  if (!tags[34735].includes(4326) || tags[34735][11]!==2) die('Expected WGS84 PixelIsPoint')
  const output = Buffer.alloc(16+4*W*H)
  ;[W,H,west,north].forEach((value,i)=>output.writeInt32LE(value,4*i))
  for (let y=0,k=0; y<H;y+=h) for (let x=0;x<W;x+=w,k++) {
    const tile = zlib.inflateSync(data.subarray(tags[324][k],tags[324][k]+tags[325][k]), {maxOutputLength:4*w*h})
    if (tile.length !== 4*w*h) die('Truncated tile')
    for (let j=0;j<h && y+j<H;j++) {
      const base = j*4*w
      for (let i=base+1;i<base+4*w;i++) tile[i] += tile[i-1]
      for (let i=0;i<w && x+i<W;i++){
        const q = 16+4*((y+j)*W+x+i)
        for(let b=0;b<4;b++) output[q+b]=tile[base+i+(3-b)*w]
      }
    }
  }
  const filename='dem_'+(north-1)+'_'+west+'.bin'
  const cells=new Float32Array(output.buffer, output.byteOffset+16,W*H)
  let low=Infinity,high=-Infinity
  for (const value of cells) {
    if(!Number.isFinite(value)||value < -500 || value>9100) die('Invalid elevation ' + value)
    low=Math.min(low,value);high=Math.max(high,value)
  }
  console.log(name, W, H, 'NoData absent', low.toFixed(2), high.toFixed(2), crypto.createHash('sha256').update(data).digest('hex'))
  fs.writeFileSync(filename,output)
}
