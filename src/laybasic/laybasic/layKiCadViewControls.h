/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright (C) 2012 Torsten Hueter, torstenhtr <at> gmx.de
 * Copyright (C) 2013-2015 CERN
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * @author Tomasz Wlostowski <tomasz.wlostowski@cern.ch>
 * @author Maciej Suminski <maciej.suminski@cern.ch>
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, you may find one here:
 * http://www.gnu.org/licenses/old-licenses/gpl-2.0.html
 * or you may search the http://www.gnu.org website for the version 2 license,
 * or you may write to the Free Software Foundation, Inc.,
 * 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA
 */

// SPDX-License-Identifier: GPL-2.0-or-later
// Modified for the Penguin KLayout fork, 2026-12-20.
// KiCad 10.0.8, https://gitlab.com/kicad/code/kicad
// commit e432beac2668303194ba2040274f9e5efe773fc0
// Adapted from common/view/{wx_view_controls,zoom_controller}.cpp and
// include/view/zoom_controller.h. Keep the macOS constant controller, wheel
// policy, magnify, gesture pan and middle-button drag parts. Qt supplies
// capture and logical pixels. Return center/scale operations to the canvas
// instead of invoking wxWidgets or KIGFX::VIEW directly.

#ifndef HDR_layKiCadViewControls
#define HDR_layKiCadViewControls

#include <QPointF>
#include <QSize>
#include <algorithm>

namespace lay
{
namespace kicad
{

class CONSTANT_ZOOM_CONTROLLER
{
public:
    static constexpr double MAC_SCALE = 0.01;
    static constexpr double MANUAL_SCALE_FACTOR = 0.001;

    explicit CONSTANT_ZOOM_CONTROLLER( double aScale = MAC_SCALE ) : m_scale( aScale ) {}

    double GetScaleForRotation( int aRotation )
    {
        aRotation = ( aRotation > 0 ) ? std::min( aRotation, 100 ) : std::max( aRotation, -100 );

        double dscale = aRotation * m_scale;

        double zoom_scale = ( aRotation > 0 ) ? ( 1 + dscale ) : 1 / ( 1 - dscale );

        return zoom_scale;
    }

private:
    double m_scale;
};


// Map the GAL operations SetCenter( GetCenter() + ToWorld( delta, false ) )
// and SetScale( GetScale() * factor, ToWorld( anchor ) ) to the canvas's
// pending screen-to-layout transform. Screen coordinates have Y down.
struct VIEW_CHANGE
{
    QPointF delta;
    QPointF anchor;
    double  factor = 1.0;
    bool    centerOnCursor = false;
};


class VIEW_CONTROLS
{
public:
    VIEW_CHANGE onWheel( int aRotation, const QPointF& aPosition, const QSize& aSize,
                         Qt::KeyboardModifiers aModifiers, bool aAlternateMode, int aSpeed ) const
    {
        const double wheelPanSpeed = 0.001;
        VIEW_CHANGE change;

        // horizontal_pan is disabled in the macOS PCB Editor profile.
        // A horizontal-only event must not move or recenter the view.
        if( aRotation == 0 )
            return change;

        // Default KiCad key bindings, plus KLayout's optional pan-first mode.
        const Qt::KeyboardModifier scrollModifierZoom = aAlternateMode ? Qt::ControlModifier : Qt::NoModifier;
        const Qt::KeyboardModifier scrollModifierPanH = aAlternateMode ? Qt::ShiftModifier : Qt::ControlModifier;

        if( aModifiers == scrollModifierZoom )
        {
            // KiCad onWheel with IsCursorWarpingEnabled(). Qt performs
            // the platform warp once, when publishing the new center.
            change.centerOnCursor = !aAlternateMode;
            change.anchor = aPosition;
            const double scale = aSpeed >= 1 && aSpeed <= 10
                               ? CONSTANT_ZOOM_CONTROLLER::MANUAL_SCALE_FACTOR * aSpeed
                               : CONSTANT_ZOOM_CONTROLLER::MAC_SCALE;
            change.factor = CONSTANT_ZOOM_CONTROLLER( scale ).GetScaleForRotation( aRotation );
        }
        else
        {
            const QPointF scrollVec = QPointF( aSize.width(), aSize.height() )
                                       * ( double( aRotation ) * wheelPanSpeed );

            if( aModifiers == scrollModifierPanH )
                change.delta.setX( -scrollVec.x() );
            else
                change.delta.setY( -scrollVec.y() );
        }

        return change;
    }

    VIEW_CHANGE onMagnify( const QPointF& aPosition, double aMagnification, bool aCenterOnCursor ) const
    {
        VIEW_CHANGE change;
        change.anchor = aPosition;
        // Penguin uses the same CenterOnCursor policy for pinch and wheel.
        change.centerOnCursor = aCenterOnCursor;
        change.factor = float( aMagnification ) + 1.0f;
        return change;
    }

    VIEW_CHANGE onPanGesture( const QPointF& aScreenDelta ) const
    {
        VIEW_CHANGE change;
        change.delta = -aScreenDelta;
        return change;
    }

    void onButton( const QPointF& aPosition, bool aPanDown )
    {
        if( aPanDown )
        {
            m_dragStartPoint = aPosition;
            m_state = DRAG_PANNING;
        }
        else
        {
            m_state = IDLE;
        }
    }

    bool dragging() const { return m_state == DRAG_PANNING; }

    VIEW_CHANGE onMotion( const QPointF& mousePos )
    {
        VIEW_CHANGE change;
        if( m_state == DRAG_PANNING )
        {
            change.delta = m_dragStartPoint - mousePos;
            m_dragStartPoint = mousePos;
        }
        return change;
    }

private:
    enum STATE { IDLE, DRAG_PANNING };
    STATE                    m_state = IDLE;
    QPointF                  m_dragStartPoint;
};

}
}

#endif
