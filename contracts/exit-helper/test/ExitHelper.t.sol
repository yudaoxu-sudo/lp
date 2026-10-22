// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {ExitHelper} from "../src/ExitHelper.sol";

contract MockERC20 {
    string public name; string public symbol; uint8 public decimals = 18;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;
    constructor(string memory n, string memory s) { name = n; symbol = s; }
    function mint(address to, uint256 amt) external { balanceOf[to] += amt; }
    function approve(address sp, uint256 amt) external returns (bool) { allowance[msg.sender][sp] = amt; return true; }
    function transfer(address to, uint256 amt) external returns (bool) { balanceOf[msg.sender] -= amt; balanceOf[to] += amt; return true; }
    function transferFrom(address from, address to, uint256 amt) external returns (bool) {
        allowance[from][msg.sender] -= amt; balanceOf[from] -= amt; balanceOf[to] += amt; return true;
    }
}

contract MockPM {
    struct P { address token0; address token1; uint128 liquidity; uint128 owed0; uint128 owed1; }
    mapping(uint256 => P) public pos;
    mapping(uint256 => address) public ownerOf;
    mapping(uint256 => address) public getApproved;
    mapping(address => mapping(address => bool)) public isApprovedForAll;

    function set(uint256 id, address owner, address t0, address t1, uint128 liq) external {
        pos[id] = P(t0, t1, liq, 0, 0); ownerOf[id] = owner;
    }
    function setApproval(uint256 id, address sp) external { getApproved[id] = sp; }
    function positions(uint256 id) external view returns (uint96, address, address, address, uint24, int24, int24, uint128, uint256, uint256, uint128, uint128) {
        P memory p = pos[id];
        return (0, address(0), p.token0, p.token1, 3000, 0, 0, p.liquidity, 0, 0, p.owed0, p.owed1);
    }
    function decreaseLiquidity(INonfungiblePositionManager.DecreaseLiquidityParams calldata d) external payable returns (uint256, uint256) {
        P storage p = pos[d.tokenId];
        require(p.liquidity == d.liquidity, "liq");
        p.liquidity = 0;
        p.owed1 = uint128(d.liquidity);
        return (0, d.liquidity);
    }
    function collect(INonfungiblePositionManager.CollectParams calldata c) external payable returns (uint256, uint256) {
        P storage p = pos[c.tokenId];
        uint256 a1 = p.owed1; p.owed1 = 0;
        if (a1 > 0) MockERC20(p.token1).transfer(c.recipient, a1);
        return (0, a1);
    }
    function burn(uint256 id) external payable {
        P storage p = pos[id];
        require(p.liquidity == 0 && p.owed0 == 0 && p.owed1 == 0, "not empty");
        delete ownerOf[id];
    }
}

contract MockRouter {
    function swapExactTokensForTokens(uint256 amountIn, uint256 minOut, address[] calldata path, address to, uint256) external returns (uint256[] memory) {
        MockERC20(path[0]).transferFrom(msg.sender, address(this), amountIn);
        uint256 out = amountIn * 2;
        require(out >= minOut, "minOut");
        MockERC20(path[path.length - 1]).mint(to, out);
        uint256[] memory amounts = new uint256[](path.length);
        amounts[0] = amountIn; amounts[path.length - 1] = out;
        return amounts;
    }
}

import {INonfungiblePositionManager} from "../src/ExitHelper.sol";

contract ExitHelperTest is Test {
    MockERC20 usdt; MockERC20 meme; MockPM pm; MockRouter router; ExitHelper helper;
    address owner = address(this);

    function setUp() public {
        usdt = new MockERC20("USDT", "USDT");
        meme = new MockERC20("MEME", "MEME");
        pm = new MockPM(); router = new MockRouter();
        helper = new ExitHelper(owner, address(pm), address(router));
        pm.set(1, owner, address(usdt), address(meme), 1000e18);
        pm.setApproval(1, address(helper));
        meme.mint(address(pm), 1000e18);
    }

    function test_fullExit() public {
        uint16[3] memory bps = [uint16(5000), 5000, 0];
        uint256[3] memory mins = [uint256(0), 0, 0];
        address[] memory path = new address[](2);
        path[0] = address(meme); path[1] = address(usdt);
        helper.exit(1, 1000e18, 0, 0, address(meme), address(usdt), path, bps, mins, block.timestamp + 100);
        assertEq(usdt.balanceOf(owner), 2000e18);
        assertEq(meme.balanceOf(owner), 0);
        assertEq(pm.ownerOf(1), address(0));
    }

    function test_revertNotOwner() public {
        uint16[3] memory bps = [uint16(5000), 5000, 0];
        uint256[3] memory mins = [uint256(0), 0, 0];
        address[] memory path = new address[](2);
        path[0] = address(meme); path[1] = address(usdt);
        vm.prank(address(0xBEEF));
        vm.expectRevert();
        helper.exit(1, 1000e18, 0, 0, address(meme), address(usdt), path, bps, mins, block.timestamp + 100);
    }

    function test_revertBadTranches() public {
        uint16[3] memory bps = [uint16(5000), 4000, 0];
        uint256[3] memory mins = [uint256(0), 0, 0];
        address[] memory path = new address[](2);
        path[0] = address(meme); path[1] = address(usdt);
        vm.expectRevert();
        helper.exit(1, 1000e18, 0, 0, address(meme), address(usdt), path, bps, mins, block.timestamp + 100);
    }
}
