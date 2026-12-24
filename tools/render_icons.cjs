// Regenerate committed PNG and multi-size ICO from the workbench mark.
// Optional maintainer dependency: playwright-core and an installed Microsoft Edge.
const fs = require('node:fs')
const path = require('node:path')
const { chromium } = require('playwright-core')
const root = path.join(__dirname, '..')
const assets = path.join(root, 'frontend/public/assets')
const svg = fs.readFileSync(path.join(assets, 'brand.svg'), 'utf8')
const sizes = [16, 20, 24, 28, 32, 40, 48, 56, 64, 72, 96, 128, 256]

async function render() {
  const browser = await chromium.launch({channel: 'msedge', headless: true})
  try {
    const page = await browser.newPage()
    const images = []
    for (const size of sizes) {
      const png = await page.evaluate(async ({svg, size}) => {
        // Give the blue outline a white backing on dark wallpapers. At small
        // sizes adjust stroke width while retaining the original path geometry.
        const weight = size <= 20 ? 2.1 : size <= 32 ? 1.8 : 1.5
        const mark = svg.replace('<rect ', '<rect fill="white" ')
          .replaceAll('stroke-width="1.5"', 'stroke-width="' + weight + '"')
          .replace('viewBox="0 0 28 28"', 'viewBox="1 1 26 26"')
        const image = new Image()
        image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(mark)
        await image.decode()
        const canvas = document.createElement('canvas')
        canvas.width = canvas.height = size
        const ctx = canvas.getContext('2d')
        ctx.drawImage(image, 0, 0, size, size)
        return canvas.toDataURL().split(',')[1]
      }, {svg, size})
      images.push(Buffer.from(png, 'base64'))
    }
    // Windows ICO directory followed by the original 32-bit PNG frames.
    const header = Buffer.alloc(6 + 16 * sizes.length)
    header.writeUInt16LE(1, 2)
    header.writeUInt16LE(sizes.length, 4)
    let offset = header.length
    images.forEach((image, i) => {
      const pos = 6 + 16 * i
      header[pos] = header[pos + 1] = sizes[i] % 256
      header.writeUInt16LE(1, pos + 4)
      header.writeUInt16LE(32, pos + 6)
      header.writeUInt32LE(image.length, pos + 8)
      header.writeUInt32LE(offset, pos + 12)
      offset += image.length
    })
    fs.writeFileSync(path.join(assets, 'app_icon.png'), images[sizes.indexOf(32)])
    fs.writeFileSync(path.join(root, 'src/backdropcraft/assets/backdropcraft.ico'), Buffer.concat([header, ...images]))
  } finally {
    await browser.close()
  }
}

render().catch(err => { console.error(err); process.exitCode = 1 })
