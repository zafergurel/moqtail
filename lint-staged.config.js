import { existsSync } from 'node:fs'
import { dirname } from 'node:path'

/** The folder of the crate a file belongs to: the nearest one up with a Cargo.toml. */
function crateOf(file) {
  for (let dir = dirname(file); dir !== '.' && dir !== '/'; dir = dirname(dir)) {
    if (existsSync(`${dir}/Cargo.toml`)) return dir
  }
  return undefined
}

/**
 * @filename: lint-staged.config.js
 * @type {import('lint-staged').Configuration}
 */
export default {
  '(apps|libs)/**/*.{rs,toml}': (files) => {
    const projects = [...new Set(files.map(crateOf).filter((project) => project !== undefined))]
    return projects.flatMap((project) => {
      const manifestPathArg = `--manifest-path=${project}/Cargo.toml`
      const all = `--all-targets --all-features`
      return [
        // Run cargo clippy once for every changed project
        `cargo clippy ${manifestPathArg} ${all} --fix --allow-dirty -- -D warnings`,
        // Run cargo fmt once for every changed project
        `cargo fmt ${manifestPathArg}`,
        // Run cargo build once for every changed project
        `cargo build ${manifestPathArg} ${all}`,
        // Run cargo check once for every changed project
        `cargo check ${manifestPathArg} ${all}`,
        // Run cargo test once for every changed project
        `cargo test ${manifestPathArg} ${all}`,
      ]
    })
  },

  // Run build/test for all changed projects (at once)
  '(apps|libs)/**/*.ts*': () => [
    'npm run build', // The order of builds matter
    'npm run test',
  ],

  // Run prettier for rest of the files
  '*': ['prettier --ignore-unknown --write'],
}
